"""
A document tab's page: up to six panes, each a :class:`SolarRadioImageTab`
showing one image, in a grid under one header, between the tools and the
inspector.

What stands round the images is the active pane's. Each pane builds its own
tools, pages of the inspector, strip and part of the header; the page keeps each
kind in a stack and shows the active pane's, so clicking another pane swaps
every control to it while the inspector keeps the page it was on.

Without an image there is only the start page: the frame comes with the first
one (``show_frame``), before it is drawn, which then has its place at once.

A page has one, two, four or six slots; one without an image offers to add one
(or takes a dropped file). With more than one slot each pane gets a header: its
letter on its colour, the file's name, what the image is, a close button. The
page is what the window's tabs hold; ``tab_widget.currentWidget()`` is the
current page's active pane.
"""

import os
import re
from contextlib import contextmanager

from PyQt5.QtCore import (
    QAbstractAnimation,
    QEasingCurve,
    QEvent,
    QPoint,
    QRect,
    QRectF,
    QSettings,
    QSize,
    Qt,
    QTimer,
    QVariantAnimation,
    pyqtSignal,
)
from PyQt5.QtGui import QColor, QKeySequence, QPainter, QPalette, QPen
from PyQt5.QtWidgets import (
    QAction,
    QActionGroup,
    QApplication,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QShortcut,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QTabWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..processing.composite_choices import clocks, far_apart
from ..processing.differences import in_words
from ..processing.image_meta import utc_time
from ..ui.activity import FRAME_MS, begin_activity
from ..ui.busy import busy, delete_after_work, is_asking, is_busy
from ..ui.controls import show_state
from ..ui.empty_canvas import Small, SmallForm, Start
from ..ui.folding_page import SpacedPage
from ..ui.geometry import COVERED
from ..ui.icons import icon, set_icon
from ..ui.image_rows import Note, in_whole_parts
from ..ui.indicator import paint_ring, spin_now
from ..ui.messages import toast
from ..ui.styles import CONTROL_SMALL, RADIUS, SPACE_L, _qt_deleted, theme_manager
from ..ui.widgets import (
    as_typed,
    discard,
    link_button,
    quiet_button,
    with_widest_digits,
)
from ..utils.saved_settings import saved
from ..utils.words import listed
from .compare_sync import (
    FRAME_NAMES,
    PaneSync,
    apart,
    format_angle,
    frame_kind,
    has_steps,
)
from .header import PageHeader, clock_on_screen, of_cube, without_spacecraft
from .image_range import share_anew
from .playback import Player
from .region_commands import is_region_file
from .start_page import images_elsewhere
from .status_line import PaneValues
from .timeline import timeline_shown

MAX_PANES = 6
LETTERS = "ABCDEF"
# The layouts: slots, icon, what the button says
LAYOUTS = (
    (1, "square", "One image"),
    (2, "columns-2", "Two images side by side"),
    (3, "columns-3", "Up to three images side by side"),
    (4, "grid-2x2", "Up to four images in a grid"),
    (6, "grid-3x2", "Up to six images in two rows of three"),
)
GRID_GAP = 6
# A change of layout happens under a picture of the image area as it
# was: a wash of the background comes over it, with a spinner, while the
# panes draw themselves into their new places (held at most VEIL_HOLD_MS
# for each), then the new layout fades in
VEIL_DIM_MS = 200
VEIL_DIM_LEVEL = 0.7  # how much of the picture the wash takes
VEIL_REVEAL_MS = 260
VEIL_HOLD_MS = 900
SPINNER_SIZE = 36  # the spinner's diameter, in points


# The pages of the inspector, and the pane's attribute with its part of each
IMAGES = "Images"  # the page of more than one image (images_page.py): it has a part that is of all panes, too
PAGES = (
    ("Display", "display_page"),
    ("Measure", "measure_page"),
    ("Time", "time_page"),
    ("Info", "info_page"),
    (IMAGES, "layers_block"),
)

# How wide the inspector is, as it was left last, and between what it can be
INSPECTOR_WIDTH = "main/inspector_width"
INSPECTOR_PAGE = "main/inspector_page"
INSPECTOR_SHOWN = "main/inspector_shown"
WIDTH, NARROWEST, WIDEST = 336, 320, 440  # (all of its tabs stand beside each other in the narrowest)
PICTURE_LEAST = 400  # pixels that the image always has


def _positions(size):
    """(row, column) of each slot of a layout of ``size``."""
    if size == 1:
        return [(0, 0)]
    if size in (2, 3):
        return [(0, column) for column in range(size)]
    if size == 4:
        return [(0, 0), (0, 1), (1, 0), (1, 1)]
    return [(0, 0), (0, 1), (0, 2), (1, 0), (1, 1), (1, 2)]


class _Veil(QWidget):
    """A picture of the image area as it was, over it while the panes
    settle into a new layout: a wash of the page's background comes over
    it as they rebuild, a spinner turning at its centre, and the new
    layout fades in once they have drawn."""

    def __init__(self, page, host):
        super().__init__(page)
        self._picture = host.grab()
        self._colour = page.palette().color(QPalette.Window)
        colours = theme_manager.palette
        self._accent = QColor(colours["accent_text"])
        self._track = QColor(colours["text_3"])
        self._track.setAlphaF(0.25)
        self.setGeometry(QRect(host.mapTo(page, QPoint(0, 0)), host.size()))
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self._dim = 0.0  # how far the wash has come over the picture
        self._reveal = 0.0  # how far the new layout shows through
        self._waiting = set()
        self._drawn = False
        self._revealing = None
        self._then = None  # what to do once dimmed
        self.raise_()
        self.show()
        page.installEventFilter(self)
        self._dimming = _tween(self, VEIL_DIM_MS, QEasingCurve.OutCubic, self._set_dim)
        self._dimming.finished.connect(self._dimmed)
        self._frames = QTimer(self)  # the spinner turns from ui.indicator's clock
        self._frames.timeout.connect(self.update)
        self._frames.start(FRAME_MS)

    def dimmed(self):
        return self._dimming.state() != QAbstractAnimation.Running

    def when_dimmed(self, callback):
        """Call ``callback`` once the picture has gone to the background
        (the change can then happen with nothing moving in view)."""
        self._then = callback
        if self.dimmed():
            self._dimmed()

    def _dimmed(self):
        then, self._then = self._then, None
        if then is not None:
            then()
        self._maybe_reveal()

    def wait_for(self, panes):
        """Hold until each of ``panes`` has drawn (or the hold runs out)."""
        self._waiting = set(panes)
        if not self._waiting:
            self.fade()
        else:
            QTimer.singleShot(VEIL_HOLD_MS * len(self._waiting), self.fade)

    def drawn(self, pane):
        if _plot_due(pane):
            return
        self._waiting.discard(pane)
        if not self._waiting:
            self.fade()

    def fading(self):
        return self._drawn

    def fade(self):
        """The panes are in place: show them once the dip is complete."""
        if _qt_deleted(self):
            return
        self._drawn = True
        self._maybe_reveal()

    def _maybe_reveal(self):
        if not self._drawn or self._revealing is not None or _qt_deleted(self):
            return
        if not self.dimmed():
            return  # finished() brings us back
        self._revealing = _tween(self, VEIL_REVEAL_MS, QEasingCurve.InOutSine, self._set_reveal)
        self._revealing.finished.connect(self._done)

    def _set_dim(self, value):
        self._dim = value
        self.update()

    def _set_reveal(self, value):
        self._reveal = value
        self.update()

    def paintEvent(self, _event):
        # The picture under a wash of the background that thickens as the
        # veil dims, leaving the picture showing through; the whole thins
        # as the new layout is revealed
        showing = 1.0 - self._reveal
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setOpacity(showing * showing)  # the picture goes first
        painter.drawPixmap(0, 0, self._picture)
        painter.setOpacity(showing)
        wash = QColor(self._colour)
        wash.setAlphaF(self._dim * VEIL_DIM_LEVEL)
        painter.fillRect(self.rect(), wash)
        self._paint_spinner(painter, showing * self._dim)
        painter.end()

    def _paint_spinner(self, painter, opacity):
        """The ring every spinner has, at the centre."""
        if opacity <= 0:
            return
        size = SPINNER_SIZE
        rect = QRectF(
            (self.width() - size) / 2, (self.height() - size) / 2, size, size
        )
        painter.setOpacity(opacity)
        # A soft disc of the background behind it, so the ring reads over
        # a bright image too
        backing = QColor(self._colour)
        backing.setAlphaF(0.55)
        painter.setPen(Qt.NoPen)
        painter.setBrush(backing)
        painter.drawEllipse(rect.adjusted(-12, -12, 12, 12))
        paint_ring(painter, rect, spin_now(), self._accent, self._track, 3)

    def _done(self):
        if _qt_deleted(self):
            return
        self.hide()
        self.setParent(None)
        self.deleteLater()
        then, self._then = self._then, None
        if then is not None:
            then()  # gone early: the change still happens

    def eventFilter(self, watched, event):
        # The page resized under the picture: it no longer fits, so go
        if event.type() == QEvent.Resize:
            self._done()
        return False


def _plot_due(pane):
    """Whether ``pane`` has a plot scheduled (drawn compact, say): it is not
    there yet, a draw now being of the old picture at the new size. (One that
    was closed meanwhile has none.)"""
    timer = None if _qt_deleted(pane) else getattr(pane, "_plot_timer", None)
    return timer is not None and timer.isActive()


def _tween(owner, duration, easing, on_value):
    """A 0 to 1 animation of ``duration`` ms, ``on_value`` called with
    each value, started at once."""
    tween = QVariantAnimation(owner)
    tween.setDuration(duration)
    tween.setStartValue(0.0)
    tween.setEndValue(1.0)
    tween.setEasingCurve(easing)
    tween.valueChanged.connect(on_value)
    tween.start()
    return tween


# The overlays that go from pane to pane with the display: their switches and
# their styles. (Contours do not: they are of images of their own.)
SHARED_OVERLAYS = ("beam", "grid", "solar_disk", "sun_grid", "scale_bar")
OWN_COLOURS = "Differences and composites have colours of their own, which stay"


def overlay_box(pane, name):
    """``pane``'s own switch for the overlay ``name`` ("solar_disk", "grid")."""
    return getattr(pane, f"show_{name}_checkbox")


def overlay_is_drawn(pane, name):
    """Whether ``pane`` draws the overlay ``name``."""
    return pane.disk_is_drawn() if name == "solar_disk" else overlay_box(pane, name).isChecked()


def draw_overlay(pane, name, on):
    """``pane`` draws the overlay ``name`` or not, with its next drawing (not
    asked for here)."""
    if name == "solar_disk":
        pane.set_disk(bool(on))
        return
    show_state(overlay_box(pane, name), on)


def overlay_style(pane, name):
    """``pane``'s own style (a dictionary) of the overlay ``name``."""
    return getattr(pane, f"{name}_style")


def pane_name(pane):
    """The name of the file on the screen of ``pane``, as the user opened
    it, or ""."""
    return os.path.basename((pane.image_on_screen()[0] or "").rstrip("/"))


def pane_caption(pane):
    """What the header says beside the file name: the plot title's parts
    other than the time (the instrument, the frequency), then the time
    of day (of a difference both: "13:25:05 − 13:25:00"). Of a composite there
    is room for what its tab says. "" while there is no image."""
    if pane.shown_composite() is not None:
        return " · ".join(reversed(pane.composite_caption().split(" · ")))
    _path, title, time = (str(what or "") for what in pane.image_on_screen())
    name = pane_name(pane)
    words = []
    for part in (part.strip() for part in title.split(" · ")):
        if time and part.startswith(time.replace("T", " ", 1)):
            continue
        if part and part != name and part != "No Image":
            words.append(part)
    clock = clock_on_screen(pane) if time else ""
    if not clock and ("T" in time or " " in time):
        clock = time.split("T" if "T" in time else " ", 1)[1][:8]
    compared = pane.compared_on_screen()
    if compared is not None:
        clock = in_words(compared, pane.timeline.strip.decimals).clocks or clock
    if clock:
        words.append(clock)
    return " · ".join(words)


def _parts(pane):
    """What the image of ``pane`` is, the time first: ["13:26:41", "110.74 MHz"]; and
    which one of its cube, ["channel 3 of 64"]."""
    parts = pane_caption(pane).split(" · ")[::-1]
    return [without_spacecraft(part) for part in parts if not of_cube(part)], [*filter(None, map(of_cube, parts))]


def pane_words(pane):
    """What the image of ``pane`` is, in a line: "13:26:41 · 110.74 MHz"."""
    what, which = _parts(pane)
    return " · ".join(what + which)


def _taken(pane):
    """When the image on the screen of ``pane`` was taken, None if it does not say (or
    says what is no time: 25:61)."""
    return utc_time(pane.image_on_screen()[2])


def words_of(panes):
    """{pane: what its image is}, as :func:`pane_words` has it. Where images are of several
    days, or are taken so soon after each other that two would say the same, the time
    says that, too: "9 Mar 13:00 · 110.74 MHz", "13:26:41.5 · 110.74 MHz"."""
    said = {pane: pane_words(pane) for pane in panes}
    own = {pane: its.split(" · ")[0] for pane, its in said.items()}  # (a difference has two times there)
    times = {pane: _taken(pane) for pane in panes}
    times = {pane: time for pane, time in times.items() if time and re.fullmatch(rf"{time:%H:%M:%S}(\.\d+)?", own[pane])}
    days = len(times) > 1 and far_apart(*times.values())
    if days or len({said[pane] for pane in times}) < len(times):
        for pane, clock in zip(times, clocks(*times.values())):
            if days or len(clock) > len(own[pane]):  # (those of a strip with parts of a second have them)
                said[pane] = clock + said[pane][len(own[pane]):]
    return said


def _caption_tip(pane):
    """What there is no room for in the caption of a pane with a composite."""
    return pane.image_on_screen()[1] if pane.shown_composite() is not None else ""


class _Name(QLabel):
    """The name of a file, that gives way to what is beside it: it is
    shortened in the middle. The whole text is its tooltip."""

    def __init__(self, role="PaneName", parent=None):
        super().__init__(parent)
        self.setTextFormat(Qt.PlainText)
        self.setObjectName(role)
        self._full = ""
        self.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Preferred)

    def setFullText(self, text, tip=""):
        self.setToolTip(as_typed(tip or text))
        if text != self._full:
            self._full = text
            self.updateGeometry()
            self._elide()

    def sizeHint(self):
        metrics = self.fontMetrics()
        return QSize(metrics.horizontalAdvance(self._full) + 4, metrics.height())

    def minimumSizeHint(self):
        return QSize(0, self.fontMetrics().height())

    def resizeEvent(self, event):
        self._elide()
        super().resizeEvent(event)

    def _elide(self):
        self.setText(self._shortened(self.fontMetrics(), max(0, self.width() - 2)))

    def _shortened(self, metrics, room):
        shown = metrics.elidedText(self._full, Qt.ElideMiddle, room)
        # (a letter either side of "…" says nothing: "S…s")
        return shown if shown == self._full or len(shown) >= 6 else ""


class _Words(_Name):
    """What a pane's image is, over it: all of it before the name of its file
    has any room. Where that is not enough it leaves out its last parts: the time
    of day, at its beginning, is what tells a series' images apart. The whole of
    it, or more, is its tooltip."""

    def sizeHint(self):
        metrics = self.fontMetrics()
        return QSize(metrics.horizontalAdvance(with_widest_digits(metrics, self._full)) + 4, metrics.height())

    def minimumSizeHint(self):
        return self.sizeHint()

    def _shortened(self, metrics, room):
        return in_whole_parts(metrics, self._full, room)


def _repolish(widget):
    widget.style().unpolish(widget)
    widget.style().polish(widget)


class PaneFrame(QFrame):
    """One pane of a page, with a header over it while the page shows
    more than one: the pane's letter on its colour, what the image is, the
    name of its file, and a close button. The frame takes the accent
    while its pane is the active one; pressing anywhere in it makes it
    so."""

    def __init__(self, pane, page):
        # A child of the page's grid host from the start (the grid places
        # it later, which may wait for a transition): the pane's window
        # is the main window at once, as loading an image expects
        super().__init__(page._grid_host)
        # Sized by the grid's stretch alone, not by what the pane would
        # like: every slot of a layout the same size, full or empty
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.setObjectName("PaneFrame")
        self.pane = pane
        self._page = page
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(0)

        self.header = QFrame()
        self.header.setObjectName("PaneHeader")
        self.header.setToolTip("Double-click: this image alone, and all of them again")
        self.header.setContextMenuPolicy(Qt.CustomContextMenu)
        self.header.customContextMenuRequested.connect(lambda at: self.open_menu(self.header.mapToGlobal(at)))
        row = QHBoxLayout(self.header)
        row.setContentsMargins(8, 0, 4, 0)
        row.setSpacing(8)
        self.badge = QLabel("A")
        self.badge.setObjectName("PaneBadge")
        row.addWidget(self.badge)
        self.caption = _Words()
        row.addWidget(self.caption)
        self.name = _Name("Caption")
        row.addWidget(self.name)
        row.addStretch()
        self.notice = Note()  # why it does not follow the image being edited
        row.addWidget(self.notice)
        self.link_button = QToolButton()
        self.link_button.setObjectName("RowButton")
        self.link_button.setFixedSize(CONTROL_SMALL, CONTROL_SMALL)
        self.link_button.setCheckable(True)  # (on, and coloured, while it does not follow: as a rule all do)
        self.link_button.setAccessibleName("Go its own way")
        self.link_button.setAutoRaise(True)
        self.link_button.toggled.connect(lambda alone: self._page.set_linked(self.pane, not alone))
        row.addWidget(self.link_button)
        self.all_button = link_button("", lambda: self._page.enlarge(self.pane))
        self.all_button.setToolTip("Show the images side by side again (a double-click on this line, too)")
        self.all_button.hide()
        row.addWidget(self.all_button)
        self.close_button = QToolButton()
        self.close_button.setObjectName("RowButton")
        self.close_button.setFixedSize(CONTROL_SMALL, CONTROL_SMALL)
        self.close_button.setToolTip("Close this picture")
        self.close_button.setAccessibleName("Close picture")
        set_icon(self.close_button, "x")
        self.close_button.setAutoRaise(True)
        self.close_button.clicked.connect(lambda: self._page.close_pane(self.pane))
        row.addWidget(self.close_button)
        self._layout.addWidget(self.header)
        self._layout.addWidget(pane, 1)
        self._enlarged = False

        # Pressing the pane, its canvas or its header makes it the active one
        for widget in (self.header, pane, pane.canvas, getattr(pane, "empty_canvas", None)):
            if widget is not None:
                widget.installEventFilter(self)
        self.refresh_link()
        self.refresh()
        pane.content_changed.connect(self.refresh_link)  # (its files are read after the image)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.MouseButtonPress:
            self._page.set_active_pane(self.pane)
        elif event.type() == QEvent.MouseButtonDblClick and watched is self.header:
            self._page.enlarge(self.pane)
        return False

    def open_menu(self, at):
        """What one wants with the image of this pane, or with its place: a menu at the
        place ``at`` of the screen."""
        self._page.player.stop()  # (it is of the image on screen)
        menu = self.pane.name_menu(self.header)
        menu.addSeparator()
        if self._has_others():
            follows = menu.entry("Follow the other pictures", self.link_button.click)
            follows.setCheckable(True)
            follows.setChecked(self.pane.linked)
        alone = self._page.enlarged is self.pane
        menu.entry(self._all_of_them() if alone else "This image alone", lambda: self._page.enlarge(self.pane))
        if self._has_others():
            menu.entry("Close this picture", self.close_button.click)
        menu.popup(at)

    def _has_others(self):
        """Whether there is an image beside it: with empty places alone it has
        nothing to follow, and its tab is what closes."""
        return len(self._page.panes) > 1

    def _all_of_them(self):
        """What there is to go back to from this image alone."""
        count = len(self._page.panes)
        return {1: "Empty places", 2: "Both images"}.get(count, f"All {count} images")

    def set_letter(self, letter):
        self.badge.setText(letter)
        self.badge.setProperty("letter", letter)
        _repolish(self.badge)

    def set_single(self, single):
        """Alone on the page: no header, no border (the look of one image)."""
        self.header.setVisible(not single)
        self.setProperty("single", "true" if single else "false")
        _repolish(self)
        # The frame measures its border again only when told: without this a
        # pane that was alone and one added to it had images of two sizes
        QApplication.sendEvent(self, QEvent(QEvent.StyleChange))

    def set_enlarged(self, enlarged):
        """It has the room of all panes, and offers the way back to them; or it
        is one among the others."""
        self._enlarged = enlarged
        self.all_button.setText(self._all_of_them())
        self.all_button.setVisible(enlarged)
        self.close_button.setVisible(self._has_others() and not enlarged)
        self.refresh_link()

    def set_active(self, active):
        self.setProperty("active", "true" if active else "false")
        _repolish(self)

    def refresh(self):
        """The header follows the pane's image."""
        self.say(*self._page.told(self.pane))

    def say(self, words, name):
        """The header says what the image is, and the ``name`` of its file."""
        tips = _caption_tip(self.pane), pane_name(self.pane), self.header.toolTip()
        self.caption.setFullText(words, "\n".join(filter(None, tips)))
        self.name.setFullText(name)

    def refresh_link(self):
        """The link: whole, or broken where the image goes its own way. One that
        cannot follow the active pane (another sky frame, or no sky in common)
        has a badge in its place, which says why."""
        pane = self.pane
        page = self._page
        on = pane.linked
        show_state(self.link_button, not on)
        set_icon(self.link_button, "link-2" if on else "link-2-off")
        word, why, cannot = goes_alone(pane, page)
        self.notice.say(word, why, cannot)
        self.name.setVisible(not word)  # (that takes its room)
        self.link_button.setVisible(self._has_others() and not (cannot or self._enlarged))
        if cannot:
            self.link_button.setToolTip(why)
        elif on:
            self.link_button.setToolTip(
                "Follows the other pictures (click to let it go its own way)" + stays_behind(pane, page)
            )
        else:
            self.link_button.setToolTip("Goes its own way (click to follow the other pictures)")


def unfollowed(pane, page):
    """(why, badge) when linked ``pane`` cannot follow the active pane:
    its image is in another sky frame, or shares no sky with the active
    one; (None, None) otherwise, also while the active one goes its own way."""
    active = page.active_pane
    if (
        not pane.linked
        or active is None
        or pane is active
        or not active.linked
        or pane.current_image_data is None
        or active.current_image_data is None
    ):
        return None, None
    letter = page.letter(active)
    kind, active_kind = frame_kind(pane), frame_kind(active)
    if kind != active_kind:
        own, theirs = (
            f"an image in {FRAME_NAMES[one]}" if one in FRAME_NAMES else "an image without coordinates" for one in (kind, active_kind))
        return (
            f"Linked, but its own view: {own} cannot follow {theirs}, as picture {letter} is",
            "Other coordinates",
        )
    distance = apart(pane, active)
    if distance is not None:
        return (
            f"Linked, but its own view: this image and that of picture {letter} share no "
            f"sky ({format_angle(distance)} apart, centre to centre), so zoom, pan, "
            "the crosshair and regions do not reach it. Open an image of the "
            "same part of the sky to compare them.",
            "No overlap",
        )
    return None, None


def goes_alone(pane, page):
    """(a word on why the image of ``pane`` does not go along with the others, "" where
    it does; that in a sentence; whether it cannot, though the user has it linked)."""
    why, word = unfollowed(pane, page)
    if word:
        return word, why, True
    if pane.linked:
        return "", "", False
    return "Own way", "It does not follow the others: the link in its head has it do so again", False


def stays_behind(pane, page):
    """What to say of a linked ``pane`` that has nothing to step to, or does
    not play along, or keeps its own range while the active pane's is shared,
    for it is of something else; else ""."""
    said = ""
    if pane.current_image_data is None:
        return said
    if page.sync.on["frames"] and not has_steps(pane):
        said += "\nIt does not step along: there is no other image to step to"
    elif page.sync.on["frames"] and pane._is_remote_mode and not pane.timeline.along_planes:
        said += "\nIt steps along, but does not play along: its images are on a server"
    shared = page.sync.in_range()
    if shared and pane not in shared:
        here = "a composite" if pane.painted_composite() is not None else " · ".join(filter(None, pane.range_key()))
        there = " · ".join(filter(None, page.active_pane.range_key()))
        said += f"\nIts range is its own: {here} here, {there} in picture {page.letter(page.active_pane)}"
    return said


class EmptySlot(QFrame):
    """A slot of the grid without an image: it asks for one to be chosen
    (``addRequested``), and offers the images that ``elsewhere()`` says are open in the
    other tabs, as (path, what it is) (``pathRequested``)."""

    addRequested = pyqtSignal(int)  # the slot's index
    pathRequested = pyqtSignal(int, str)  # ... and the path

    def __init__(self, letter, index=0, elsewhere=tuple, parent=None):
        super().__init__(parent)
        self.setObjectName("EmptySlot")
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.letter, self.index, self._elsewhere, self._offered = letter, index, elsewhere, None
        self.badge = QLabel(letter, self)
        self.badge.setObjectName("PaneBadge")
        self.badge.setProperty("letter", letter)
        self._form = SmallForm(self)
        self._form.pathRequested.connect(lambda path: self.pathRequested.emit(self.index, path))
        self.offer()

    def paintEvent(self, event):
        """Its ground, and round it a dashed line. (That of a style sheet is one of dots, which
        a scaled screen has pale at one side and dark at another.)"""
        super().paintEvent(event)
        pen = QPen(QColor(theme_manager.palette["edge"]), 1, cap=Qt.FlatCap)
        pen.setDashPattern([4, 4])
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(pen)
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), RADIUS, RADIUS)
        painter.end()

    @property
    def add_button(self):
        return self._form.button

    @property
    def others(self):
        """The buttons of the images that are open in other tabs."""
        return self._form.others

    def offer(self):
        """What can come here, as it is now."""
        others = tuple(self._elsewhere())
        if others != self._offered:
            self._offered = others
            start = Start("", "Open…", "An image to show here", lambda: self.addRequested.emit(self.index))
            self._form.offer(Small("image", "No image here yet", "", start, "or drop an image here", others))
            self._fit()

    def _fit(self):
        self.badge.adjustSize()
        self.badge.move(9, 7)  # (where the header of a pane has it, which would have as much room)
        self._form.fit(self.size() - QSize(0, 1), 2 * self.badge.y() + self.badge.height())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()

    def showEvent(self, event):
        super().showEvent(event)
        self.offer()  # (others are open, or there is a pane less)


class ImagePage(QWidget):
    """The page of one document tab. ``panes`` are its SolarRadioImageTabs
    in slot order; ``active_pane`` the one the shared controls work on;
    ``layout_size`` how many slots the grid shows."""

    def __init__(self, name="", parent=None):
        super().__init__(parent)
        self.setObjectName(name)
        self.closed = False  # (Qt deletes it some time after)
        self.slots = [None]  # a pane or None per slot of the layout
        self.frames = {}  # pane -> its PaneFrame
        self._slots = []
        self._active = None
        self._pane_names = {}
        self.layout_size = 1
        self._enlarged = None  # the pane that has the room of all
        self._sync_said = ""  # which panes are in sync, as the status bar said it last
        self.full_axes = False  # compare panes drawn with ticks and labels
        self.colorbar = False  # and a colorbar under each image
        self._veil_widget = None
        self._redraw = None  # (activity, panes yet to draw, how many) of a redraw of several
        self._opening_drop = False  # dropped files are being opened
        self._refused = None  # then, of several: takes why one does not open
        self.sync = PaneSync(self)
        self.player = Player(self)
        self.sharing_tool = False  # (a pane is giving the others its tool)
        self.tool_card = None  # of the tool in the hand (core/tool_card.py)
        self.put_line = None  # of an image that came beside one of another instrument (core/put_it.py)
        self.undo_offered = None  # (the notice with Undo or Redo, what it says of the last change)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self._framed = None  # (whether there is something to stand round, whether that is hidden: a full screen)
        self._layout_actions = self._layout_choices()
        self.header = PageHeader(self)
        layout.addWidget(self.header)

        # Each part has its place before what is in it is made: what comes into
        # another widget Qt goes through again, with all that is in it
        splitter = self._splitter = QSplitter(Qt.Horizontal, self)
        splitter.setHandleWidth(1)
        splitter.setChildrenCollapsible(False)

        # The tools of the active pane, then the panes with its strip under them
        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        self._rails = QStackedWidget(self)
        self._rails.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Expanding)
        body.addWidget(self._rails)
        column = QWidget(splitter)
        column_layout = self._column = QVBoxLayout(column)
        column_layout.setContentsMargins(0, 0, 0, 0)
        column_layout.setSpacing(0)
        self._grid_host = QWidget()
        self._grid = QGridLayout(self._grid_host)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setSpacing(0)
        column_layout.addWidget(self._grid_host, 1)
        self._timelines = QStackedWidget()
        self._timelines.hide()
        column_layout.addWidget(self._timelines)
        column.setMinimumWidth(PICTURE_LEAST)
        splitter.addWidget(column)

        self.inspector = self._build_inspector()
        self.inspector.setMinimumWidth(NARROWEST)
        self.inspector.setMaximumWidth(WIDEST)
        splitter.addWidget(self.inspector)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 0)
        self._take_width()
        splitter.splitterMoved.connect(self._keep_width)
        body.addWidget(splitter, 1)
        layout.addLayout(body, 1)
        self.show_frame()

        # The file-stepping keys, for the active pane ([ ] { })
        for keys, kind in (("[", "prev"), ("]", "next"), ("{", "first"), ("}", "last")):
            QShortcut(QKeySequence(keys), self).activated.connect(
                lambda kind=kind: self._active_step(kind)
            )

    def _active_step(self, kind):
        if self._active is not None:
            self._active.step_by_key(kind)

    # -------------------------------------------- what stands round the images
    def framed(self):
        """Whether there is an image, or a place for one among others."""
        return self.layout_size > 1 or any(pane.canvas_shown() for pane in self.panes)

    def show_frame(self):
        """The header, the tools, the strip and the inspector are there while
        there is something for them to be about; without an image there is only
        the start page. An image is drawn next, in the room there is then."""
        framed, alone = self.framed(), self.stands_alone()
        if (framed, alone) == self._framed:
            return
        self._framed = framed, alone
        self.layout().setEnabled(False)  # (all of it at once: the image comes into the room that it keeps)
        try:
            self.header.setVisible(framed and not alone)
            self._rails.setVisible(framed and not alone)
            self.inspector.setVisible(framed and not alone and self.inspector_unfolded())
            self._take_width()
            self._place_strip(alone)
        finally:
            self.layout().setEnabled(True)
        self.cursor_values.refresh()
        if framed:
            self.header.refresh()
            self.lay_out()

    def frame_shown(self):
        """Whether the header, the tools and the rest are in sight."""
        return self._framed == (True, False)

    def stands_alone(self):
        """Whether the images have the whole screen (core/full_screen.py)."""
        full_screen = getattr(self.window(), "full_screen", None)
        return full_screen is not None and full_screen.on

    def _place_strip(self, alone):
        """The strip stands under the images, or, while they are ``alone``, over
        their foot when it is wanted."""
        self._keep_foot_free()
        if alone:
            self._column.removeWidget(self._timelines)
            self._timelines.hide()
        else:
            self._column.addWidget(self._timelines)  # (which moves one that it has)
            self._timelines.setVisible(self._strip_wanted())

    def _strip_height(self):
        return self._timelines.sizeHint().expandedTo(self._timelines.minimumSizeHint()).height()

    def _keep_foot_free(self):
        """What lies over the images stands above the place where the strip comes."""
        self._grid_host.setProperty(
            COVERED, self._strip_height() if self.stands_alone() and self._strip_wanted() else 0
        )

    def _strip_wanted(self):
        """Whether there are images to go through in any pane (so that the strip
        does not come and go with the active one), and the View menu has it on."""
        return timeline_shown() and any(pane.timeline.strip_wanted for pane in self.panes)

    def float_strip(self, shown):
        """The strip over the foot of images that are alone, or not."""
        strip, shown = self._timelines, shown and self._strip_wanted()
        if shown:
            room, high = strip.parentWidget().rect(), self._strip_height()
            strip.setGeometry(0, room.height() - high, room.width(), high)
            strip.raise_()
        strip.setVisible(shown)

    def inspector_unfolded(self):
        """Whether the inspector is to be seen, in all tabs of the window (View >
        Panel at the right)."""
        switches = getattr(self.window(), "switches", None)
        return switches is None or switches[INSPECTOR_SHOWN].isChecked()

    def unfold_inspector(self, shown):
        """Fold the inspector away, for the image to have its room, or back: in
        all tabs, and the next time."""
        self.window().switches[INSPECTOR_SHOWN].setChecked(shown)

    def refresh_inspector(self):
        self.inspector.setVisible(self.frame_shown() and self.inspector_unfolded())
        self.header.refresh()

    def _take_width(self):
        """The inspector is as wide as it was left last, in any tab."""
        QApplication.sendEvent(self._splitter, QEvent(QEvent.LayoutRequest))  # (whether it has the inspector now)
        # (what there is more than this is the image's)
        self._splitter.setSizes([PICTURE_LEAST, min(max(saved(INSPECTOR_WIDTH, WIDTH), NARROWEST), WIDEST)])

    def _keep_width(self, *_):
        QSettings("SolarViewer", "SolarViewer").setValue(INSPECTOR_WIDTH, self._splitter.sizes()[1])

    def showEvent(self, event):
        super().showEvent(event)
        self.show_frame()
        if self.frame_shown():  # (another tab may have changed them)
            self.inspector.setVisible(self.inspector_unfolded())
            self._take_width()

    def _build_inspector(self):
        """The column at the right: which pane it is about while there are
        several, and its pages (each the active pane's)."""
        from .images_page import ImagesPage

        inspector = QFrame(self._splitter)
        inspector.setObjectName("Inspector")
        layout = QVBoxLayout(inspector)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self._editing_row = self._build_editing_row()
        layout.addWidget(self._editing_row)

        tabs = self.inspector_tabs = QTabWidget()
        tabs.setObjectName("InspectorTabs")
        tabs.tabBar().setFocusPolicy(Qt.TabFocus)
        layout.addWidget(tabs, 1)
        self.images_page = ImagesPage(self)
        self._compare_panel = self.images_page.panes
        self._page_stacks = {name: QStackedWidget() for name, _attribute in PAGES if name != IMAGES}
        for name, stack in self._page_stacks.items():
            tabs.addTab(stack, name)
        self._page_stacks[IMAGES] = self.images_page.composites
        tabs.addTab(SpacedPage(self.images_page, self.images_page.layouts_of_blocks, stack.parentWidget()), IMAGES)
        self._page_wanted = saved(INSPECTOR_PAGE, "Display")
        for name in ("Time", IMAGES):
            self.offer_page(name, False)  # (until there are several to go through, or in sight)
        self.show_page(self._page_wanted)
        tabs.tabBarClicked.connect(self._keep_page)
        tabs.currentChanged.connect(self._page_shown)
        self.cursor_values = PaneValues(self)
        return inspector

    back_to_display = False  # whether the user went to that page while there were regions, and not to their numbers since

    def _keep_page(self, index):
        """The page the user went to is the one a new tab begins with."""
        if index >= 0:
            self._page_wanted = self.inspector_tabs.tabText(index)
            self.back_to_display = self._page_wanted == "Display" and bool(self._active and self._active.regions)
            QSettings("SolarViewer", "SolarViewer").setValue(INSPECTOR_PAGE, self._page_wanted)

    def _page_shown(self, index):
        """What the pages share is on the one that is open now."""
        self._page_wanted = self.inspector_tabs.tabText(index)
        if self._active is not None:
            self._active.place_settings()

    def _page_index(self, name):
        """The tab of the inspector's page ``name``, or None."""
        tabs = self.inspector_tabs
        return next((index for index in range(tabs.count()) if tabs.tabText(index) == name), None)

    def offer_page(self, name, offered):
        """The inspector has its page ``name`` among the tabs, or not. The one
        shown gives way to the first when it goes, and is in front again with
        its tab if none was gone to since."""
        tabs, index = self.inspector_tabs, self._page_index(name)
        if not offered and tabs.currentIndex() == index:
            has_keys = tabs.currentWidget().isAncestorOf(self.window().focusWidget() or self)
            tabs.setCurrentIndex(0)
            self._page_wanted = name
            if has_keys:  # (or the first control of the other page would have them)
                self._active.canvas.setFocus()
        if tabs.isTabVisible(index) != offered:
            # (Qt 5.15 forgets a layout that is still to be done when nothing changes:
            # a page offered while the inspector is hidden would have a tab 0 px wide)
            tabs.setTabVisible(index, offered)
        if offered and self._page_wanted == name:
            tabs.setCurrentIndex(index)

    def show_page(self, name):
        """The inspector shows its page ``name`` ("Measure"), if it has it, or
        as soon as it has."""
        index = self._page_index(name)
        if index is None:
            return
        self._page_wanted = name
        if self.inspector_tabs.isTabVisible(index):
            self.inspector_tabs.setCurrentIndex(index)
            if self.frame_shown() and not self.inspector_unfolded():
                self.unfold_inspector(True)

    def refresh_pages(self):
        """The inspector has the pages the active pane needs: Time with images
        to go through, Images with a composite, or with several panes."""
        pane = self._active
        if pane is not None:
            if pane.current_image_data is not None:  # (while its image is opened they stay as they are)
                self.offer_page("Time", pane.timeline.strip_wanted)
            self.offer_page(IMAGES, self.layout_size > 1 or pane.composite_is_on())
            self.images_page.refresh()
            pane.place_settings()

    def _layout_choices(self):
        """The commands that give the page so many slots as LAYOUTS has them."""
        group, actions = QActionGroup(self), {}
        group.setExclusive(True)
        for size, name, tip in LAYOUTS:
            action = actions[size] = QAction(icon(name), tip, self)
            action.setCheckable(True)
            action.setToolTip(tip)
            action.triggered.connect(lambda _checked, size=size: self.choose_layout(size))
            group.addAction(action)
        actions[1].setChecked(True)
        return actions

    def _build_editing_row(self):
        """The inspector's row over the tabs while there is more than one
        slot: which pane the controls edit, and the way to give every
        pane its display."""
        row = QFrame()
        row.setObjectName("EditingRow")
        layout = QHBoxLayout(row)
        layout.setContentsMargins(14, 0, SPACE_L - 10, 0)  # (the button's words end where the fields of the pages do)
        layout.setSpacing(8)
        self._editing_badge = QLabel("A")
        self._editing_badge.setObjectName("PaneBadge")
        layout.addWidget(self._editing_badge)
        self._editing_name = _Words()
        self._editing_name.setMinimumWidth(self._editing_name.fontMetrics().horizontalAdvance("00:00:00") + 8)
        self._editing_name.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)  # (beside its letter, also alone)
        layout.addWidget(self._editing_name)
        self._editing_apply = quiet_button("Apply to all pictures", self.apply_display_to_all)
        self._editing_apply.setProperty("dense", "true")
        layout.addWidget(self._editing_apply)
        row.hide()
        return row

    def _show_editing(self):
        """The editing row names the active pane."""
        pane = self._active
        if pane is None:
            return
        letter = self.letter(pane)
        self._editing_badge.setText(letter)
        self._editing_badge.setProperty("letter", letter)
        _repolish(self._editing_badge)
        name = pane_name(pane)
        self._editing_name.setFullText(self._told_apart(pane), name)
        self._editing_apply.setVisible(len(self.panes) > 1)
        self._editing_apply.setEnabled(bool(name))
        self._editing_apply.setToolTip(
            "Give every picture the colormap, stretch and gamma of this one and what is on it, "
            "and its range where the Stokes product and unit match.\n" + (OWN_COLOURS if name else "Open an image first")
        )

    # ----------------------------------------------------------- panes
    def stack_of(self, name):
        """What holds the pages ``name`` (of PAGES), one of each pane; or what each
        has of its own in the "header", its "rail" and its "strip"."""
        return {"header": self.header.panes, "rail": self._rails, "strip": self._timelines, **self._page_stacks}[name]

    def _chrome(self, pane):
        """(stack, the pane's widget for it) for each piece of chrome."""
        own = {"header": pane.top_bar, "rail": pane.rail, "strip": pane.timeline.strip}
        own.update((name, getattr(pane, attribute)) for name, attribute in PAGES)
        return [(self.stack_of(name), widget) for name, widget in own.items()]

    def add_pane(self, pane, slot=None, coming=False):
        """Take ``pane`` (a SolarRadioImageTab built for this page) into
        ``slot``, or the first free one (the layout grows when none is);
        the first pane added is the active one. Its image is ``coming`` next,
        or not."""
        if len(self.panes) >= MAX_PANES:
            raise ValueError(f"a page holds at most {MAX_PANES} pictures")
        if slot is None or not (0 <= slot < len(self.slots)) or self.slots[slot] is not None:
            slot = self.free_slot()
        pane.page = self
        pane.inspector_tabs = self.inspector_tabs
        for stack, widget in self._chrome(pane):
            stack.addWidget(widget)
        pane.timeline.join(self.player)
        pane.content_changed.connect(self.header.refresh)  # (its place among the files is known after the image)
        self.frames[pane] = PaneFrame(pane, self)
        pane.take_range_switch()
        if slot is None:
            self._resize_slots(self._fitting_layout(len(self.panes) + 1))
            slot = self.free_slot()
            self.slots[slot] = pane
            self.set_layout(len(self.slots), coming=pane if coming else None)
        else:
            self.slots[slot], self._enlarged = pane, None
            self._place_panes(coming=pane if coming else None)
        # The overlays every pane draws, the new one draws too, and alike
        for name in self._compare_panel.overlay_switches:
            box = overlay_box(pane, name)
            others = [p for p in self.panes if p is not pane]
            if others and all(overlay_is_drawn(p, name) for p in others):
                overlay_style(pane, name).update(overlay_style(self._active, name))
                box.setChecked(True)
            box.toggled.connect(lambda _on: self._compare_panel.refresh_overlays())
        if self._active is None:
            self.set_active_pane(pane)
        else:
            self._active.share_tool()  # (the page's tool)
        return pane

    def new_pane(self, slot=None, coming=False):
        """A pane of this page, in ``slot`` or the first free one (the
        layout grows if every slot is taken). None when the page is full.
        One whose image is ``coming`` next has its place at once."""
        if len(self.panes) >= MAX_PANES:
            return None
        from ..viewer import SolarRadioImageTab

        pane = SolarRadioImageTab(self, "")
        self.add_pane(pane, slot, coming)
        pane.downsample_toggle.setChecked(self.window().fast_preview)
        return pane

    def remove_pane(self, pane, still=False):
        """Close ``pane``; its slot is left empty, the other panes where
        they are. The only pane stays. ``still`` as in :meth:`_place_panes`."""
        if pane not in self.panes or len(self.panes) == 1:
            return
        index = self.slots.index(pane)
        self.slots[index] = None
        if self._enlarged is pane:
            self._enlarged = None
        frame = self.frames.pop(pane)
        has_keys = frame.isAncestorOf(self.window().focusWidget() or self)
        self._pane_names.pop(pane, None)
        self.player.forget(pane)
        for stack, widget in self._chrome(pane):
            stack.removeWidget(widget)  # (it stays its child until it is deleted: without a parent Qt would
            theme_manager.forget_with(widget)  # give all in it their look once more. Each may be the last to go)
            delete_after_work(widget)
        if self._active is pane:
            self._active = None
            # The nearest pane after it takes over, else the nearest before
            after = [p for p in self.slots[index:] if p is not None]
            before = [p for p in self.slots[:index] if p is not None]
            self.set_active_pane(after[0] if after else before[-1])
        pane.cleanup()
        self._grid.removeWidget(frame)
        frame.hide()
        theme_manager.forget_with(frame)
        delete_after_work(frame)
        if has_keys and self._active.canvas_shown():  # (or what comes next in the window would have them)
            self._active.canvas.setFocus()
        if len(self.panes) == 1 and not self._active.linked:
            self._active.linked = True  # (alone it has no way of its own: the next image beside it goes along)
            self._active.take_range_switch()
        self._place_panes(still=still)
        self.refresh_timelines()
        share_anew(self)

    def close_pane(self, pane):
        """The user closes ``pane``: the last one that is left has the page alone."""
        self.remove_pane(pane, still=len(self.panes) > 2 and pane is not self._enlarged)
        if len(self.panes) == 1:
            self.set_layout(1)
            status = self.window().statusBar()
            if status.currentMessage() == self._sync_said:
                status.clearMessage()  # (it was of several images)

    def move_pane(self, start, end):
        """The pane that is at the place ``start`` among the panes goes to the place
        ``end``: the others move up, and an empty slot stays where it is."""
        there = [index for index, pane in enumerate(self.slots) if pane is not None]
        panes = self.panes
        panes.insert(end, panes.pop(start))
        for index, pane in zip(there, panes):
            self.slots[index] = pane
        self._place_panes()

    def series_changed(self):
        """The images a pane goes through are others: its timeline may come
        or go, and the window's commands on them."""
        self.refresh_timelines()
        self.header.refresh()  # (it says which of them is shown)
        window = self.window()
        if hasattr(window, "refresh_commands"):
            window.name_window()
            window.refresh_commands()

    def refresh_timelines(self):
        """The strip under the images comes and goes with what there is to go
        through."""
        self.refresh_pages()
        self._keep_foot_free()
        wanted = self._strip_wanted()
        if wanted != self._timelines.isVisibleTo(self) and not self.stands_alone():
            self._timelines.setVisible(wanted)
            self.lay_out()  # (an image is drawn next in the room there is then)

    def lay_out(self):
        """Give the panes the sizes they have in this page now, also while it
        is hidden (behind another tab, or before its session is open)."""
        if self.isVisible():
            self.layout().activate()
        else:
            self.grab(QRect(0, 0, 1, 1))  # (what is hidden gets no new size otherwise)

    def open_in_new_pane(self, path, slot=None, position=None):
        """Show the image at ``path`` in a new pane, in ``slot`` or the
        first free one, as ``_open_at`` does. Returns whether it loaded (None
        if cancelled), as ``open_image_path``; a pane whose image did not
        load goes again. The window is about the pane there was until then, or
        it would have no image for a moment."""
        pane = self.new_pane(slot, coming=True)
        if pane is None:
            return False
        pane.goes_again = True
        pane.await_image(path, at_once=True)
        loaded = self._open_at(pane, path, position)
        self._turn_to(pane, loaded)
        return loaded

    def _turn_to(self, pane, loaded):
        """The new ``pane`` is the active one if its image is there, or goes again."""
        if loaded and pane.current_image_data is not None:
            self.set_active_pane(pane)
        else:
            self.remove_pane(pane)

    def _open_at(self, pane, path, position):
        """``pane`` opens ``path``; while it loads, it says which of several
        that is, if ``position`` (n, of) is given."""
        pane.batch_position, pane.batch_refused = position, self._refused
        try:
            return pane.open_path(path)
        finally:
            pane.batch_position = pane.batch_refused = None

    def add_image(self, slot=None):
        """Choose an image for ``slot`` (the first free one otherwise), here or
        on the server that is connected: where that shown last is."""
        from ..ui.open_image import choose_image
        from ..ui.recent_files import last_image_folder

        window = self.window()
        shown = [pane for pane in self.panes if pane.imagename]
        there = bool(shown) and shown[-1]._is_remote_mode
        start = shown[-1].source_folder() if shown and not there else last_image_folder()
        connection = getattr(window, "remote_connection", None)
        if connection is not None and connection.is_connected():
            self._add_remote_image(window, slot, "server" if there else "computer", start)
            return
        these = "this one" if len(self.panes) == 1 else "these"
        path = choose_image(self.window(), f"An image side by side with {these}", start, "Add")
        if path:
            self.open_in_new_pane(path, slot)

    def _add_remote_image(self, window, slot, begin, start):
        """An image of the server, or of this ``computer``, into ``slot``."""
        from .file_navigation import FileNavigationMixin

        def on_image(local_path, is_remote, folder):
            pane = self.new_pane(slot, coming=True)
            if pane is None:
                return
            pane.goes_again = True
            pane.await_image(local_path, at_once=True)
            self._turn_to(pane, pane.show_remote_image(window, local_path, is_remote, folder))

        FileNavigationMixin.browse_remote(window, on_image, begin=begin, start=start)

    @property
    def active_pane(self):
        return self._active

    @property
    def panes(self):
        """The panes, in the order of their slots."""
        return [pane for pane in self.slots if pane is not None]

    def places(self):
        """Where the panes are in the grid: pane -> (row, column)."""
        return {pane: place for pane, place in zip(self.slots, _positions(self.layout_size)) if pane is not None}

    def told(self, pane):
        """(what the image of ``pane`` is, the name of its file where another pane
        says the same of its own: two versions of one image)."""
        return self._told(dict.fromkeys([*self.panes, pane]))[pane]

    def _told_apart(self, pane):
        """The same in fewer words: of images that are all of one time, without it."""
        its, all_ = self.told(pane)[0], [said for said, _name in self._told(self.panes).values()]
        time, _, rest = its.partition(" · ")
        return rest if rest and len(all_) > 1 and all(said.startswith(f"{time} · ") for said in all_) else its

    def _told(self, panes):
        """{pane: what :meth:`told` says of it}."""
        words, told = words_of(panes), {}
        for pane, its in words.items():
            name = pane_name(pane)
            alike = its and list(words.values()).count(its) > 1
            told[pane] = its or name or "No image", name if alike else ""
        return told

    def _name_panes(self):
        """The heads say what the images are, each what tells it from the others, and so
        does the inspector of the one that it is about."""
        for pane, told in self._told(self.panes).items():
            self.frames[pane].say(*told)
            if pane is self._active:
                self._editing_name.setFullText(told[0], pane_name(pane))

    def letter(self, pane):
        """The letter of ``pane``'s slot (its badge)."""
        return LETTERS[self.slots.index(pane)]

    def free_slot(self):
        """The first slot without a pane, or None."""
        return next((index for index, pane in enumerate(self.slots) if pane is None), None)

    def set_active_pane(self, pane):
        """The shared controls show and work on ``pane``."""
        if pane not in self.panes or pane is self._active:
            return
        self._active = pane
        for stack, widget in self._chrome(pane):
            stack.setCurrentWidget(widget)
        pane.refresh_tool_card()  # (it stands over this one)
        self._show_editing()
        self.refresh_pages()
        for other, frame in self.frames.items():
            frame.set_active(other is pane)
        self._compare_panel.refresh_overlays()
        self._compare_panel.refresh_stats()
        self.refresh_sync()
        self.header.refresh()
        self.update_title()
        self.player.pane_chosen(pane)
        if self._enlarged not in (None, pane):
            self.enlarge(pane)

    def pane_changed(self, pane):
        """``pane``'s image changed: its header and the title follow."""
        self._name_panes()
        self._compare_panel.refresh_overlays()
        self._compare_panel.refresh_stats()
        self._show_editing()
        self.refresh_sync()
        self.header.refresh()
        self.update_title()
        if self.put_line is not None:
            self.put_line.refresh()

    # ------------------------------------------------------------ sync
    def set_sync(self, key, on):
        """Turn one way of following each other on, in which the others then
        have what the active pane has, or off."""
        self.sync.on[key] = bool(on)
        self.player.followers_changed()
        if key == "range" and self._active is not None:  # (the switch on the page Display, of the panes linked)
            linked = [pane for pane in self.panes if pane.linked]
            leader = self._active if self._active in linked or not linked else linked[0]
            leader.set_same_range(on)
        elif key == "frames" and self._active is not None:
            self._active.one_range.follow()  # (it holds all they step through from now on)
        if on and self._active is not None:
            if key == "view":
                self.sync.share_view(self._active)
            elif key == "range":
                self.sync.share_range(self._active)
        self.refresh_sync()  # (last: a pane drawn anew says so in the status bar)

    def set_linked(self, pane, on):
        """``pane`` follows the others (taking their view, and sharing regions
        with them), or goes its own way."""
        pane.linked = bool(on)
        self.player.followers_changed()
        if on:
            pane.take_range_switch()
            self.sync.linked(pane)
        share_anew(self)
        self.refresh_sync()

    def sync_all(self):
        for pane in self.panes:
            pane.linked = True
            pane.take_range_switch()
        self.player.followers_changed()
        for pane in self.panes:
            if pane is not self._active:
                self.sync.linked(pane)
        share_anew(self)
        self.refresh_sync()

    def refresh_sync(self):
        """The page Images, the headers' link toggles and the status bar say
        which panes are in sync."""
        shared = [(what, listed(list(map(self.letter, panes)))) for what, panes in self.sync.shared()]
        everyone = listed(list(map(self.letter, self.panes)))
        for frame in self.frames.values():
            frame.refresh_link()
        self._compare_panel.refresh_rows()
        self._compare_panel.refresh_following()
        self.cursor_values.clear()
        # (a page behind the one shown is drawn, too, and has no say then)
        if self.layout_size > 1 and self.isVisibleTo(self.window()):
            count = len([pane for pane in self.panes if pane.current_image_data is not None])
            said = f"{count} images" + "".join(
                f" · {'all' if letters == everyone else letters} follow each other on {what}" for what, letters in shared)
            stray = self.unfollowed_note()
            if stray:
                said += f" · {stray}"
            said = said if count > 1 else ""  # (there is nothing to say of one, beside a place without an image)
            status = self.window().statusBar()
            # (each drawing of a pane comes here, too: what a new one says of
            # its view stays until it, or the panes in sync, change)
            if said != self._sync_said or said and status.currentMessage() != (self.sync.note or None):
                status.showMessage(said)
            self._sync_said = said

    def unfollowed_note(self):
        """Which linked panes cannot follow the active one, for the status
        bar; "" when every one can."""
        stray = [pane for pane in self.panes if unfollowed(pane, self)[1]]
        if not stray or self._active is None:
            return ""
        return (
            f"{listed([self.letter(pane) for pane in stray])} cannot follow "
            f"{self.letter(self._active)}: {'its head says' if len(stray) == 1 else 'their heads say'} why"
        )

    def regions_changed(self):
        """A region drawn (or mirrored): the tables of the page Images follow,
        and the window's commands on a region."""
        self._compare_panel.refresh_stats()
        window = self.window()
        if hasattr(window, "refresh_commands"):
            window.refresh_commands()

    # --------------------------------------------------------- display
    def set_full_axes(self, on):
        """Draw the panes with their ticks and labels (``on``) or as the
        image alone."""
        self.full_axes = bool(on)
        self._follow_redraw(self._apply_compact())

    def set_colorbar(self, on):
        """Draw a colorbar under each pane's image (``on``) or none."""
        self.colorbar = bool(on)
        self._follow_redraw(self._apply_compact())

    def set_overlay(self, name, on):
        """Every pane draws the overlay ``name`` ("solar_disk", "grid") or not."""
        changing = [pane for pane in self.panes if overlay_box(pane, name).isChecked() != bool(on)]
        for pane in changing:
            overlay_box(pane, name).setChecked(bool(on))
        self._compare_panel.refresh_overlays()
        self._follow_redraw(pane for pane in changing if pane.current_image_data is not None)

    def _apply_compact(self):
        """Each pane drawn the way the layout wants: compact (no title)
        beside others, with the axes and the colorbar the page's switches ask
        for; one that has the room of all as an image alone. Returns the panes
        that will draw again."""
        redrawing = []
        for pane in self.panes:
            compact = self.layout_size > 1 and pane is not self._enlarged
            wanted = (compact, compact and self.full_axes, compact and self.colorbar)
            if (pane.compact_plot, pane.pane_axes, pane.pane_colorbar) != wanted:
                pane.compact_plot, pane.pane_axes, pane.pane_colorbar = wanted
                if pane.current_image_data is not None:
                    pane.schedule_plot()
                    redrawing.append(pane)
        return redrawing

    def _follow_redraw(self, panes):
        """Say how far a redraw of several ``panes`` has got, until each has
        drawn (or the time it might take has passed)."""
        panes = set(panes)
        self._redraw_over()
        if len(panes) < 2:
            return
        task = begin_activity("Drawing the pictures…", self, blocking=False)
        task.update(done=0, total=len(panes))
        self._redraw = (task, panes, len(panes))
        QTimer.singleShot(VEIL_HOLD_MS * len(panes), lambda task=task: self._redraw_over(task))

    def _redraw_over(self, task=None):
        """The redraw being followed is over (if it is ``task``'s, when given)."""
        if self._redraw is not None and task in (None, self._redraw[0]):
            self._redraw[0].finish()
            self._redraw = None

    def apply_display_to_all(self):
        """Give every pane the active pane's colormap, stretch, gamma and
        overlays (SHARED_OVERLAYS), and its range where the Stokes product
        and unit match. The colours are for what is of its kind: a difference
        has its own, about no change, and those of a composite are its layers'."""
        source = self._active
        if source is None:
            return
        composite = source.painted_composite() is not None  # (its image's display is not on screen)
        colours = None if composite else (
            source.cmap_combo.currentText(), source.stretch_combo.currentText(), source.gamma_entry.text()
        )
        display = None if composite else source._shown_display()  # (what the range is of, and the range)
        overlays = {
            name: (overlay_is_drawn(source, name), overlay_style(source, name))
            for name in SHARED_OVERLAYS
        }
        others = [pane for pane in self.panes if pane is not source]
        apart = [pane for pane in others if pane.current_image_data is not None and pane._look_kind != source._look_kind]
        with busy("Applying the display to the pictures…", self) as task:
            for index, pane in enumerate(others):
                if len(others) > 1:
                    task.update(done=index, total=len(others))
                    pane.batch_position = (index + 1, len(others))
                try:
                    self._take_display(pane, None if pane in apart else colours, display, overlays)
                finally:
                    pane.batch_position = None
        self._compare_panel.refresh_overlays()
        letter, kept = self.letter(source), " ".join(self.letter(pane) for pane in apart)
        if composite:
            said = f"What is on picture {letter} is on all pictures now: its colours are those of a composite"
        elif apart:
            keep = "keeps its colours" if len(apart) == 1 else "keep their colours"
            said = f"The display of picture {letter} applied to all pictures; {kept} {keep}: a difference has its own"
        else:
            said = f"The display of picture {letter} applied to all pictures"
        self.window().statusBar().showMessage(said)

    def _take_display(self, pane, colours, display, overlays):
        """``pane`` shows the display given, and draws again: ``colours``
        (colormap, stretch, gamma) or None, the range of ``display`` (a
        _shown_display, or None) where it is of what the pane shows."""
        controls = (
            pane.cmap_combo,
            pane.stretch_combo,
            pane.gamma_slider,
            pane.gamma_entry,
            pane.vmin_entry,
            pane.vmax_entry,
        )
        for control in controls:
            control.blockSignals(True)
        try:
            if colours is not None:
                cmap, stretch, gamma = colours
                pane.cmap_combo.setCurrentText(cmap)
                pane.stretch_combo.setCurrentText(stretch)
                pane.gamma_entry.setText(gamma)
                try:
                    pane.gamma_slider.setValue(int(float(gamma) * 20))
                except ValueError:
                    pass
            if display is not None and pane.range_key() == display[0]:
                pane.show_range(*display[1:])
                pane.show_range_preset(None)
            for name, (on, style) in overlays.items():
                draw_overlay(pane, name, on)
                overlay_style(pane, name).update(style)
        finally:
            for control in controls:
                control.blockSignals(False)
        pane.update_gamma_slider_state()
        pane.refresh_overlay_rows()
        if pane.current_image_data is not None:
            pane.update_display()

    # ---------------------------------------------------------- layout
    def combined(self):
        """How more than one image is looked at here, in a word or two; "" while
        an image is shown alone."""
        pane, beside = self._active, "Side by side" if self.layout_size > 1 else ""
        if beside and self.enlarged is None:
            return beside
        if pane.shown_composite() is not None:
            return "Composite"
        return "Difference" if pane.difference is not None else beside  # (also on the base, which is an image itself)

    def show_alone(self):
        """The image of the active pane alone: the other panes go, a composite
        waits for the key C, a difference is the image itself again. It is seen
        as before the composite, which went closer to its sources by itself."""
        pane = self._active
        if self.layout_size > 1:
            for other in self.panes:
                if other is not pane:
                    self.remove_pane(other)
            self.set_layout(1)
        elif pane.shown_composite() is not None:
            pane.show_composite(False, view_too=True)
        elif pane.difference is not None:
            pane.show_difference("")

    @property
    def enlarged(self):
        """The pane that has the room of all while the others wait unseen, or None."""
        return self._enlarged

    def enlarge(self, pane):
        """``pane`` has the room of all, the others wait unseen; or all are in
        sight again."""
        self._enlarged = None if self._enlarged is pane else pane
        self.set_active_pane(pane)
        self._place_panes()

    def _images_elsewhere(self):
        """The images of the other tabs, for a slot without one."""
        return images_elsewhere(self.window(), self.panes)

    def _open_beside_others(self, slot, path):
        """The image ``path``, open in another tab, comes into ``slot``: of a folder of
        which no pane here has an image, the one nearest in time to that of the active
        pane, as its button says."""
        active = self._active
        folders = {os.path.dirname(pane.source_path()) for pane in self.panes if pane.imagename}
        if active is not None and active.imagename and os.path.dirname(path) not in folders:
            path = active.nearest_in_its_folder(path)
        if path:
            self.open_in_new_pane(path, slot)

    @staticmethod
    def _fitting_layout(count):
        """The smallest layout with room for ``count`` panes."""
        for size, _icon, _tip in LAYOUTS:
            if size >= count:
                return size
        return MAX_PANES

    def choose_layout(self, size):
        """The user wants ``size`` slots. The status line says so: what it says of the
        layout before may still stand there."""
        self.set_layout(size)
        self.window().statusBar().showMessage(self._layout_actions[self.layout_size].text())

    def set_layout(self, size, coming=None):
        """Show ``size`` slots (one of LAYOUTS); not fewer than there are panes.
        ``coming`` as in :meth:`_place_panes`."""
        if size not in self._layout_actions or size < len(self.panes):
            self._layout_actions[self.layout_size].setChecked(True)
            return
        self.layout_size, self._enlarged = size, None
        self._layout_actions[size].setChecked(True)
        self._resize_slots(size)
        self.header.refresh()  # (at once: the panes themselves are placed once the page has dimmed)
        self._place_panes(coming=coming)

    @contextmanager
    def places_for(self, count):
        """Places for ``count`` more images that open one after the other: those that
        are there move once then, not again with each. Places that none came to go again."""
        had, wanted = self.layout_size, self._fitting_layout(len(self.panes) + count)
        if wanted > had:
            self.set_layout(wanted)
        try:
            yield
        finally:
            needed = max(had, self._fitting_layout(len(self.panes)))
            if needed < self.layout_size and not self.closed:
                self.set_layout(needed)

    def arrange(self, size, slots, full_axes=False, colorbar=False):
        """Lay a new page out as a session has it, before its images are
        there: ``size`` slots with a pane in each of ``slots`` (its first
        pane in the first of them). Returns the panes, by their slots."""
        for switch, on in (
            (self._compare_panel.full_axes_switch, full_axes),
            (self._compare_panel.colorbar_switch, colorbar),
        ):
            switch.setChecked(bool(on))
        if size not in self._layout_actions or size <= max(slots):
            size = self._fitting_layout(max(slots) + 1)
        self.slots = [None] * size
        self.slots[slots[0]] = self._active
        self.set_layout(size)
        return {slot: self.slots[slot] or self.new_pane(slot) for slot in slots}

    def _resize_slots(self, size):
        """``size`` slots: more are empty at the end; with fewer, the panes
        keep their slots if they fit, else close up from the first."""
        if size < len(self.slots) and any(self.slots[size:]):
            panes = self.panes
            self.slots = panes + [None] * (size - len(panes))
        else:
            self.slots = (self.slots + [None] * size)[:size]

    def _veil(self, needed):
        """The picture of the image area that covers the change of layout
        about to happen, if the page is on screen to see it, and it is
        ``needed`` or there already; None otherwise."""
        veil = self._veil_widget
        if veil is not None and (_qt_deleted(veil) or veil.fading()):
            veil = self._veil_widget = None
        if needed and veil is None and self.isVisible() and not self.rect().isEmpty():
            veil = self._veil_widget = _Veil(self, self._grid_host)
        return veil

    def pane_drawn(self, pane):
        """``pane``'s canvas drew itself afresh."""
        self.sync.canvas_drawn(pane)
        veil = self._veil_widget
        if veil is not None and not _qt_deleted(veil):
            veil.drawn(pane)
        if self._redraw is not None and pane in self._redraw[1] and not _plot_due(pane):
            task, waiting, total = self._redraw
            waiting.discard(pane)
            task.update(done=total - len(waiting))
            if not waiting:
                self._redraw_over()

    def _place_panes(self, now=False, coming=None, still=False):
        """Lay the panes out in the grid, a slot offering an image where
        there is none; alone, a pane fills the grid without a header. On
        screen, the change happens under a picture of the image area as
        it was: once that has dipped to the background the panes move,
        and the new layout fades in once they have drawn. A new pane whose
        image is ``coming`` has its place before that is read, or it would be
        drawn in another size first; one that takes longer than the page takes
        to dim is waited for in its place. ``still``: no pane goes anywhere, or
        gets another size, so there is nothing to cover."""
        veil = self._veil(needed=not still)
        if veil is not None and not now and coming is None:
            veil.when_dimmed(lambda: self._place_panes(now=True))
            return
        # The plots first: a pane with a plot scheduled skips the draw its
        # resize would ask for, so it draws once, by its plot, at its new
        # size
        sizes = {pane: pane.canvas.size() for pane in self.panes if pane.canvas.isVisible()}
        self._apply_compact()
        while self._grid.count():
            item = self._grid.takeAt(0)
            widget = item.widget()
            if widget in self._slots:
                discard(widget)
        self._slots = []
        single = self.layout_size == 1
        gap = 0 if single else GRID_GAP
        self._grid.setSpacing(gap)
        self._grid.setContentsMargins(gap, gap, gap, gap)
        places = dict(enumerate(_positions(self.layout_size)))
        if self._enlarged is not None:
            places = {self.slots.index(self._enlarged): (0, 0)}
        for pane, frame in self.frames.items():
            frame.setVisible(self._enlarged in (None, pane))
        positions = places.values()
        for index, (row, column) in places.items():
            pane = self.slots[index]
            if pane is not None:
                frame = self.frames[pane]
                frame.set_letter(LETTERS[index])
                frame.set_single(single)
                frame.set_enlarged(pane is self._enlarged)
                self._grid.addWidget(frame, row, column)
                frame.show()  # (only what is shown takes its room in the grid)
                frame.lower()  # (the card of a profile may reach over the next pane)
            else:
                slot = EmptySlot(LETTERS[index], index, self._images_elsewhere)
                slot.addRequested.connect(self.add_image)
                slot.pathRequested.connect(self._open_beside_others)
                self._grid.addWidget(slot, row, column)
                slot.show()
                slot.lower()
                self._slots.append(slot)
        rows = 1 + max(row for row, _column in positions)
        columns = 1 + max(column for _row, column in positions)
        for row in range(2):
            self._grid.setRowStretch(row, 1 if row < rows else 0)
        for column in range(3):
            self._grid.setColumnStretch(column, 1 if column < columns else 0)
        self.setAcceptDrops(not single)
        self.refresh_pages()
        self._editing_row.setVisible(not single)
        self.cursor_values.clear()
        self.show_frame()
        self.header.refresh()
        self._show_editing()
        for size, action in self._layout_actions.items():
            action.setEnabled(size >= len(self.panes))
            action.setToolTip(
                dict((s, t) for s, _i, t in LAYOUTS)[size]
                if size >= len(self.panes)
                else "Close a picture first"
            )
        self._compare_panel.refresh()
        self.refresh_sync()
        self.update_title()
        if veil is not None:
            self._grid.activate()  # (the canvases have their new sizes)
            veil.wait_for(  # (a pane that keeps its size has nothing to draw)
                pane for pane in self.panes
                if pane is coming or pane.imagename and pane.canvas.isVisible()
                and (_plot_due(pane) or pane.canvas.size() != sizes.get(pane))
            )
            if coming is not None:
                veil.when_dimmed(lambda: coming.current_image_data is None and veil.drawn(coming))

    # ----------------------------------------------------------- drops
    def dragEnterEvent(self, event):
        if self.layout_size > 1 and any(url.isLocalFile() for url in event.mimeData().urls()):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        self.dragEnterEvent(event)

    def dropEvent(self, event):
        """A file dropped on a pane replaces its image; on a slot (or the
        gaps), it goes in a new pane; more files fill the slots after."""
        paths = [url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()]
        if not paths or self._opening_drop:
            event.ignore()
            return
        event.acceptProposedAction()
        target = self._target_at(event.pos())
        # Not in here: the application the files come from waits for this
        self._opening_drop = True
        window = self.window()
        QTimer.singleShot(0, lambda: self._open_when_free(paths, target, window))

    def _open_when_free(self, paths, target, window):
        """A drop comes through while another image loads: ``paths`` wait for
        that. In tabs of the ``window`` if a session took this page's place."""
        if is_busy() or is_asking():
            QTimer.singleShot(100, lambda: self._open_when_free(paths, target, window))
        elif _qt_deleted(self) or self.closed:
            window.open_paths(paths)
        else:
            images = [path for path in paths if not is_region_file(path)]
            if images:
                with self.places_for(len(images) - isinstance(target, PaneFrame)):
                    self._open_dropped(images, target)
            elif isinstance(target, PaneFrame) and not _qt_deleted(target):
                self.set_active_pane(target.pane)
            self._opening_drop = False
            for path in filter(is_region_file, paths):  # (on the image dropped last, or on)
                window.import_regions(path, self._active)

    def _open_dropped(self, paths, target):
        """Open ``paths``, the first where they were dropped (``target``), in
        turn, saying how far along; Stop at one leaves the rest unopened.
        What did not open is said at the end, all at once."""
        if target is not None and _qt_deleted(target):
            target = None
        into_pane = isinstance(target, PaneFrame)
        total = 0
        name = os.path.basename(paths[0].rstrip("/"))
        task = begin_activity(f"Opening {name}…", self, blocking=False)
        opened = 0
        outcome, full = "", False
        refused = self._refused = [] if len(paths) > 1 else None
        try:
            for index, path in enumerate(paths):
                # Asked for each file: one that did not load left its pane free
                room = MAX_PANES - len(self.panes) + (into_pane and index == 0)
                if room <= 0:
                    full = True
                    break
                total = min(len(paths), index + room)
                position = None
                if total > 1:
                    position = (index + 1, total)
                    name = os.path.basename(path.rstrip("/"))
                    task.update(label=f"Opening {name}…", done=index, total=total)
                if index == 0 and into_pane:
                    self.set_active_pane(target.pane)
                    loaded = self._open_at(target.pane, path, position)
                else:
                    slot = target.index if index == 0 and isinstance(target, EmptySlot) else None
                    loaded = self.open_in_new_pane(path, slot, position)
                if loaded is None:  # cancelled
                    outcome = f"Stopped: {opened} of {len(paths)} files opened"
                    break
                opened += bool(loaded)
                if total > 1:
                    task.update(done=index + 1)
        finally:
            task.finish()
            self._opening_drop, self._refused = False, None
        if refused:
            self.window().say_unopened(refused, len(paths))
        room = f"tab has room for {MAX_PANES} images"
        if full and not opened and not refused:
            way = "Close one of them first, or drop the file on an image to have it in its place."
            toast(self, f"A {room}", way, tone="warning")
        elif full:
            outcome = f"Opened {opened} of {len(paths)} files: a {room}"
        if outcome:  # (else the status line says how many images there are now, and what of them goes together)
            self.window().statusBar().showMessage(outcome)

    def _target_at(self, pos):
        """The pane frame or slot under ``pos`` (page coordinates), or None."""
        local = self._grid_host.mapFrom(self, pos)
        for index in range(self._grid.count()):
            widget = self._grid.itemAt(index).widget()
            if widget is not None and widget.geometry().contains(local):
                return widget
        return None

    # ---------------------------------------------------------- naming
    def pane_renamed(self, pane, name):
        """``pane`` now shows the image called ``name``: the tab follows."""
        self._pane_names[pane] = name
        self.update_title()
        for slot in self._slots:
            slot.offer()  # (of the folder of this one another image is no longer its nearest)

    def pane_passes(self, pane):
        """Another image is on the screen of ``pane``, before its own: its
        header and the tab name that one."""
        if self.layout_size > 1:
            self._name_panes()
        if pane is self._active:
            self.header.refresh()
        self.pane_renamed(pane, pane_name(pane))

    def title(self):
        """What the tab is called: its image, or how many there are side by
        side and the first of them."""
        if len(self.panes) <= 1:
            composite = self._active.composite_caption() if self._active is not None else ""
            return composite or self._pane_names.get(self._active, "") or self.objectName()
        first = self.panes[0]
        clock = clock_on_screen(first) or self._pane_names.get(first) or pane_name(first)
        return " · ".join(filter(None, (f"{len(self.panes)} images", clock)))

    def update_title(self):
        window = self.window()
        if hasattr(window, "set_tab_title"):
            window.set_tab_title(self, self.title(), self.tab_caption())

    def tab_caption(self):
        """The time and frequency of a tab's one image ("13:25:00 ·
        110.74 MHz"), which stand for a long file name. There is no room for
        more than the two times of a difference, or for the channel that a
        frequency is of."""
        if len(self.panes) != 1 or self.panes[0].shown_composite() is not None:
            return ""
        pane = self.panes[0]
        compared = pane.compared_on_screen()
        times = in_words(compared, pane.timeline.strip.decimals).clocks if compared is not None else ""
        what, which = _parts(pane)
        return times or " · ".join(what if len(what) > 1 else what + which)

    # --------------------------------------------------------- lifetime
    def hideEvent(self, event):
        super().hideEvent(event)
        if not event.spontaneous():  # (another tab; not a window minimized)
            self.player.leave()

    def cleanup(self):
        """Release what the panes hold once the tab is closed."""
        self.closed = True
        self.player.close()
        self._redraw_over()
        for pane in self.panes:
            pane.cleanup()
