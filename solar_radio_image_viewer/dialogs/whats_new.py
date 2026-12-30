"""
Help > What's new: the main things new since 1.3, a picture and a few words each,
with "Show me", which points at it in the main window; and what 1.3 gave wrong.

``NEW``, ``ALSO`` and ``CHANGED`` are the text, the pictures are in
dialogs/news_pictures.py. RELEASE_NOTES.md has all of it.
"""

from functools import partial
from typing import NamedTuple, Union

from PyQt5.QtCore import QEvent, QSettings, QSize, Qt, QTimer, QUrl
from PyQt5.QtGui import QDesktopServices
from PyQt5.QtWidgets import QDialog, QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from ..core.moved import Moved, Now
from ..core.places import COMMANDS
from ..ui.app import SETTINGS
from ..ui.geometry import bring_forward, go_aside
from ..ui.icons import logo_pixmap
from ..ui.messages import toast
from ..ui.styles import SPACE_L, SPACE_M, SPACE_S, SPACE_XL, SPACE_XS
from ..ui.tab_order import ReadingOrder
from ..ui.widgets import ScrollPage, button_bar, key_caps, link_button, linked
from ..ui.work_window import _KeepsItsSize, layout_with_foot
from ..utils.saved_settings import saved
from ..utils.update_checker import NOTES_PAGE
from .news_pictures import WIDTH, Picture

VERSION = "2.0"  # the one this is about
READ = "whats_new/read"  # the setting: the version whose page was opened last
BEFORE = "whats_new/used_before"  # ... whether an earlier version was used here when this one was first started
TOLD = "whats_new/told"  # ... the version of which the window has said that its menus are others
LOGO = 48  # pixels
COMES_MS = 100  # from one look whether what was asked for is there to the next
COMES_WITHIN = 80  # looks


class Thing(NamedTuple):
    name: str
    line: str
    # What it is shown by, a command of core.places or a Now with its part of the window
    # and what to do there; "" for the window itself, which the first steps show
    at: Union[str, Now]
    picture: str = ""  # one of news_pictures.PICTURES
    needs: str = ""  # the command that can act once there is what this is about

    @property
    def keys(self):
        return self.at.keys if isinstance(self.at, Now) else COMMANDS[self.at].keys if self.at else ()


INTRO = ("Since version 1.3 the menus and many names have changed. Everything is still there: {} takes the old name and "
         "shows the new place. The keys are the same but for two: Space plays the images, and the arrow keys go through them "
         "while the whole image is shown.")
NEW = (
    Thing("Everything has its place", "At the left what the mouse does, at the right how the image looks and what is "
          "measured on it, and under the picture the folder it is of. The first steps show it on your own image.", "", "window"),
    Thing("Several images in one picture", "Each at its place on the Sun: every frequency in a colour of its own, radio over "
          "EUV, three channels as red, green and blue. Combine puts them side by side as well.",
          Now("Combine", "What can be made of this image and others: in one picture, side by side, or as a difference",
              "page.header.combine_button", ("C",)), "composite", "composite"),
    Thing("Play through a folder", "The images one after another. The strip under the picture has them all in time, with their "
          "light curve: click in it, or drag along.",
          Now("The strip under the picture", "Click in the curve, or drag along it. Space plays the images.",
              "timeline.strip", ("Space",)), "strip", "play"),
    Thing("All images", "A whole folder at a glance, small, by time and frequency. Select some to compare them, or for a "
          "composite, a figure or a video.",
          Now("All images", "The folder in small pictures; another press brings the image back", "timeline.strip.all_button",
              ("O",)), "all images", "play"),
    Thing("Numbers beside the picture", "They come as you draw a region, and change as you drag it. Fit a source, and its "
          "size without the blur of the beam stands there as well.",
          Now("Region", "Drag over a source: its numbers come at the right, and Fit a source stands under them",
              "rect_action", ("B",)), "measure", "region"),
    Thing("Light curves and spectra", "How the flux, peak, size and place of a source change through a folder, at every "
          "frequency, with spectra, fits and speeds, and the dynamic spectrum of a region.", "light curves", "curves",
          "light curves"),
    Thing("The image in the dynamic spectrum", "The spectrum shows the time and frequency of the image. Drag the line there, "
          "and the images pass.", "spectrum viewer", "spectrum"),
    Thing("Save figure", "The file as it will be, before it is written: one or two columns or a slide, for paper or screen, "
          "as PDF, PNG, SVG or TIFF.",
          Now("Save", "The picture as a figure. At its arrow: the data, the regions, a video", "page.header.save_button",
              ("Ctrl+S",)), "figure", "save figure"),
)
# After them, without a picture
ALSO = (
    Thing("Find a command", "A few letters, or an everyday word, find any command, setting, colormap, open tab or image of "
          "the folder.", "find a command"),
    Thing("Difference", "The image minus the one before it, or minus the first; the next image brings the next difference.",
          "running difference"),
    Thing("Channels of a cube", "With a control beside the image, for its times as well. One of them alone can be saved, or "
          "all be made a video.", "go to channel"),
    Thing("Solar grid", "Longitudes and latitudes on the disk, as the image's observer saw them. Beside it: a scale bar, and "
          "the heights where the corona's plasma frequency is the image's.", "solar grid"),
    Thing("Regions", "They have names, stand in a table with their numbers, and go to files for CASA and DS9 and back. A "
          "right-click on the image has what can be done there.", "save regions"),
    Thing("Solar radio calculator", "Plasma frequency, density and height, drift speeds, Jy/beam and K, the Sun's angles on "
          "a date: filled in from the image shown.", "calculator"),
    Thing("Sessions", "Tabs, images, colours, contours and regions as you left them, in a file to open again or to give to "
          "others. After a crash, the next start offers what was open.", "save session"),
)

# What 1.3 gave wrong, for whoever measured with it
CHANGED = (
    "Solar X in images in RA/Dec that CASA or WSClean made: 20″ too small, in 1.4 as well, and in the files converted from them",
    "Positions on the Sun in images of the pipelines SIMPL and P-AIRCARS: up to 9″ off, in those of MeerSOLAR up to 29″",
    "The solar disk, the grid and light curves of images in RA/Dec of 1950: 0.7° beside the Sun",
    "Positions in images with a roll of their own (HMI, SOHO, STEREO) after a conversion between RA/Dec and Solar XY",
    "Gaussian fits in Solar XY: the position angle, and with it the size without the blur of the beam. The flux of Stokes Q, U and V "
    "was 0",
    "Contours in σ: up to 9% too low, and more where the noise box had been moved",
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


def used_before():
    """Whether an earlier version was used here. The first window finds that out, before it
    writes anything itself: there are settings, then."""
    settings = QSettings(*SETTINGS)
    settings.setFallbacksEnabled(False)  # (those that a Mac has for every program are none)
    if not settings.contains(BEFORE):
        settings.setValue(BEFORE, bool(settings.allKeys()))
    return saved(BEFORE, False, settings)


def unread():
    """Whether to point to it: an earlier version was used, and this one's page has not
    been opened."""
    return QSettings(*SETTINGS).value(READ, "") != VERSION and used_before()


def untold():
    """Whether the window is to say that its menus are others: once, if nothing else has."""
    return unread() and QSettings(*SETTINGS).value(TOLD, "") != VERSION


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

        layout, foot = layout_with_foot(self)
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
        things.addLayout(self._also())
        things.addSpacing(SPACE_S)
        things.addLayout(self._changed())
        things.addStretch()
        self.page = ScrollPage(body, fades=True)
        self.page.setFocusPolicy(Qt.StrongFocus)  # (the keys turn the page)
        layout.addWidget(self.page, 1)

        self.notes_link = link_button("All changes on GitHub", lambda: QDesktopServices.openUrl(QUrl(NOTES_PAGE)), flush=True)
        self.notes_link.setToolTip("The release notes of every version, in the browser")
        self.notes_link.setAutoDefault(False)
        box, _buttons = button_bar(secondary=("Close", self.reject))
        foot.addWidget(self.notes_link)
        foot.addWidget(box, 1)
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

    def _list(self, heading, about, lines):
        """``lines`` in the two columns of the things above: what they are about is where
        the pictures are."""
        row = QHBoxLayout()
        row.setSpacing(SPACE_XL)
        head = QWidget()
        head.setFixedWidth(WIDTH)
        said = QVBoxLayout(head)
        said.setContentsMargins(0, 0, 0, 0)
        said.setSpacing(SPACE_S)
        said.addWidget(_words(heading, "Heading"))
        said.addWidget(_words(about))
        row.addWidget(head, 0, Qt.AlignTop)
        column = QVBoxLayout()
        column.setSpacing(SPACE_S)
        for line in lines:
            column.addWidget(line)
        row.addLayout(column, 1)
        return row, head

    def _also(self):
        if self._main is None:
            lines = [_words(f"{thing.name}. {thing.line}") for thing in ALSO]
        else:
            lines = [linked("{}. " + thing.line, [(thing.name, partial(self.show_me, thing))]) for thing in ALSO]
        for line in lines:
            line.setObjectName("Label")
        row, _head = self._list("Also new", "A click on a name points at it in the window.", lines)
        return row

    def _changed(self):
        """What 1.3 gave wrong."""
        row, self.changed = self._list(
            "Measured with 1.3?", "These came out wrong there, and are different now.", map(_words, CHANGED))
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
            link.setToolTip("Opens images of a made-up burst, and points at it there" if example else
                            "Points at it in the window" if thing.at else "A few cards on the window itself")

    def show_me(self, thing):
        """Point at ``thing`` in the main window, once there is what it is about."""
        window = self._main
        go_aside(self)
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
        elif not self._main.show_place(record, self._back, "Back to What's new"):
            self._back()
            name = record.new_name.rstrip("…")
            toast(self, f"{name} is not to be seen now", f"{self._main.why_no_place(record)}.", tone="warning")

    def _where_is_it(self):
        self._main.show_where_is_it()

    def _back(self):
        bring_forward(self)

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
