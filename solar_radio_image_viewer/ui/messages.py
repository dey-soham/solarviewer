"""
How the program says something, one way for each kind (none of them stops
anybody):

- ``toast``: something is done and its result is elsewhere (a file saved, a
  region deleted that Undo brings back). Over the foot of the picture.
- ``say``: what one sees anyway ("Zoomed to the Sun"). In the status line, for
  a few seconds.
- ``fault``: something went wrong. In the banner at the top of its window (``Banner``,
  which also says what is missing there), with the way out. It stays until that is
  dealt with, or closed.
- ``JobLine``: something takes a while: what, how far it is, how long it still
  takes, and Stop. In the foot of a window that works on one thing. Elsewhere
  the pill of ui.activity says the same over the picture.

A question (ui.errors.ask) is only for what would be lost, and a box that has to be
read (ui.errors.show_error) for where there is no window to say it in.
"""

import logging
import sys
import time
import traceback
import weakref

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtGui import QPixmap
from PyQt5.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QStatusBar,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..utils.reasons import because, clause, ended, says_enough, sentence, together, why_failed
from .activity import Spinner
from .icons import IconLabel, set_icon
from .indicator import STOP, Pace, pill_text
from .notice import TONE_ICONS, Notice
from .saving import ELSEWHERE, could_not_save
from .styles import SPACE_M, SPACE_S, SPACE_XS, set_tone
from .widgets import ElidedLabel, WrappedLabel, link_button

logger = logging.getLogger(__name__)

SAID_MS = 6000
NOT_SAVED = "Stopped: nothing was saved"
AS_BEFORE = "Stopped: the image is shown as before"
# What a fault is about: a file saved after all, or another image shown, takes it away
SAVING, THE_IMAGE = "saving", "the image"
THE_PICTURE = "the picture"  # ...or the same image, read, filtered or put together after all, in the same pane
A_REGIONS_FILE, A_SESSION, A_MASKS_FILE = "regions", "session", "masks"  # ...or another such file
KEEPING = "keeping"  # ...but not this one: what is open is not kept for the next start
THE_PAGE = "the page"  # (of a spectrum)


def notice_of(widget):
    """The notice of the window ``widget`` is in: one for each window, so that
    two never cover each other."""
    window = widget.window()
    if getattr(window, "_toast", None) is None:
        place = getattr(window, "_image_area", None) or getattr(window, "activity_area", None)
        window._toast = Notice(window, lambda: (place and place()) or window)
    return window._toast


def settle_notice(widget):
    """The notice of the window ``widget`` is in, if there is one, takes its place again:
    something came over that, or is gone."""
    notice = getattr(widget.window(), "_toast", None)
    if notice is not None:
        notice.settle_soon()


def toast(widget, text, *notes, path="", link=None, tone="success", stays=False, puts_right=True, begun=None):
    """Say ``text`` over the foot of the picture of the window ``widget`` is
    in, or of the window, for a few seconds. ``path`` is the file it is about,
    shown under it, with "Show in folder"; ``link`` is (a verb, what it does),
    such as ("Undo", self.undo), in the place of that. ``notes`` are lines
    under it. ``tone`` is "success", "info", "warning" or "error", which stays
    until it is closed, as any does that ``stays``. That a file is saved ``puts_right``
    that one was not, which the banner says; but not one that failed since this one was
    ``begun`` (see ``fault``). Returns the notice."""
    notice = notice_of(widget)
    notice.say(text, *notes, path=path, link=link, tone=tone, stays=stays)
    if path and tone == "success" and puts_right and not _fault_since(widget, SAVING, begun):
        clear_fault(widget, SAVING)
    return notice


def fault(widget, what, why="", link=None, advice="", detail=None, about="", stays=False, begun=None):
    """Say what went wrong where ``widget`` is, in the banner there, or over the foot
    of the picture of a window that has none; it stays until it is closed.
    ``what`` ("sun.png could not be saved") and ``why`` ("the disk is full", or the
    error) make a sentence, and ``advice`` is what to do about it, unless that is
    the ``link``, (a verb, what it does). Without one, ``detail``, the traceback
    that a report of it needs, is behind "Show details…", unless what is said leaves
    nothing to report (the disk is full). ``about`` is what, done after all, takes this
    away (``clear_fault``): SAVING, say, or THE_IMAGE that is shown (FaultsOf: another
    one does, too). What is said ``stays`` beside what the link shows, such as a log.
    ``begun`` (``time.monotonic``) is when that did which failed, if others like it can go
    on at once: what the banner says of one that failed since then stays before this,
    without a link, as one cannot help them all."""
    others = _fault_since(widget, about, begun)
    if others:
        what, link, detail = together(others, what), None, None
    why = why_failed(why) if isinstance(why, BaseException) else clause(why)
    text = ended(because(what, why))
    if detail and link is None and (stays or not says_enough(text)):
        link = "Show details…", lambda: _show_details(widget.window(), text, advice, detail)
    status = widget.window().findChild(QStatusBar, options=Qt.FindDirectChildrenOnly)
    if status is not None and status.currentMessage().endswith("…"):
        status.clearMessage()  # (it still says that this is being done)
    banner = _banner_of(widget)
    if banner is not None:
        banner.say(together(text, advice), "error", link, stays, about)
        banner.whose = weakref.ref(widget)
    else:
        toast(widget, what, sentence(why), advice, link=link, tone="error")


def not_saved(widget, path, error, again, begun=None):
    """Say where ``widget`` is that ``path`` could not be written, and why: ``error``.
    ``again()`` asks for another place. ``begun``: see ``fault``."""
    logger.error("%s could not be written: %r", path, error)
    fault(widget, *could_not_save(path, error), (ELSEWHERE, again), about=SAVING, begun=begun)


def not_opened(widget, window):
    """Say where ``widget`` is that the ``window`` it was to open ("Save video") could
    not be, for the exception that is being handled."""
    logger.exception("%s could not be opened", window)
    fault(widget, f"{window} could not be opened", sys.exc_info()[1], detail=traceback.format_exc())


def clear_fault(widget, about):
    """What the banner where ``widget`` is says went wrong ``about`` something is
    put right, or no longer matters. (THE_PICTURE: that of ``widget``, not of the pane
    beside it.)"""
    banner = _banner_of(widget)
    if banner is not None and banner.about == about and (about != THE_PICTURE or banner.whose and banner.whose() is widget):
        banner.hide()


def _fault_since(widget, about, begun):
    """What the banner where ``widget`` is says went wrong ``about`` something, if that was
    told after ``begun``; "" for nothing, or if that is None."""
    banner = _banner_of(widget)
    if begun is None or banner is None or banner.isHidden() or banner.about != about or banner.told_at < begun:
        return ""
    return banner.text.text()


def _banner_of(widget):
    """The banner of the side of a window that ``widget`` is on, or of the window;
    None in one without."""
    while widget is not None:
        banner = getattr(widget, "faults", None) or getattr(widget, "banner", None)
        if isinstance(banner, Banner):
            return banner
        widget = None if widget.isWindow() else widget.parentWidget()
    return None


def _show_details(window, text, advice, detail):
    from ..app_logging import current_log
    from ..dialogs.went_wrong import WentWrong

    said = str(detail).strip()
    told = WentWrong(text.rstrip("."), advice, window, reason=said.splitlines()[-1], details=said, log=current_log())
    told.setAttribute(Qt.WA_DeleteOnClose)
    told.show()


def copy_picture(widget, picture, what="Picture"):
    """Put ``picture``, a QImage or a QPixmap, on the clipboard, and say so."""
    clipboard = QApplication.clipboard()
    if isinstance(picture, QPixmap):
        clipboard.setPixmap(picture)
    else:
        clipboard.setImage(picture)
    toast(widget, f"{what} copied, {picture.width():,} × {picture.height():,} pixels")


def say(widget, text, ms=SAID_MS):
    """Say ``text`` in the status line of the window ``widget`` is in."""
    window = widget.window()
    if hasattr(window, "statusBar"):
        window.statusBar().showMessage(text, ms)


class Banner(QFrame):
    """A line at the top of what it is about, which is not there until
    ``say(text, tone, link)`` shows it; ``link`` is (a verb, what it does)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("MessageBanner")
        self.setAttribute(Qt.WA_StyledBackground)
        row = QHBoxLayout(self)
        row.setContentsMargins(SPACE_M, SPACE_S, SPACE_S, SPACE_S)
        row.setSpacing(SPACE_S)
        self._icon = IconLabel()
        self.text = WrappedLabel()  # (it names files)
        self.text.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.text.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.link = link_button("", self._go)
        self.link.setFixedHeight(24)
        self.close_button = QToolButton()
        self.close_button.setObjectName("RowButton")
        self.close_button.setFixedSize(24, 24)
        self.close_button.setToolTip("Close")
        self.close_button.setAccessibleName("Close")
        set_icon(self.close_button, "x", 16)
        self.close_button.clicked.connect(self.hide)
        for widget, stretch in ((self._icon, 0), (self.text, 1), (self.link, 0), (self.close_button, 0)):
            row.addWidget(widget, stretch)
        self._deed, self._stays = None, False
        self._told, self.told_at = 0, 0.0  # so many things, and the last then
        self.about, self.whose = "", None  # what it says something of (as ``fault`` has it), and for which widget
        self.hide()

    def say(self, text, tone="warning", link=None, stays=False, about=""):
        """Say ``text`` until it is closed, or hidden by who said it. Its ``link``
        hides it, too ("Try again": what comes of that is what counts now), but
        not one that asks first ("Save elsewhere…"), which can be cancelled:
        only if what it does returns True has that put it right. With ``stays``
        the link only shows something, such as the log: what is said about it
        stays beside it."""
        self._told, self.told_at = self._told + 1, time.monotonic()
        text = ended(text)
        set_tone(self, tone)
        self._icon.show_icon(TONE_ICONS[tone], ink=tone)
        self.text.setText(text)
        name, self._deed = link or ("", None)
        self._stays, self.about, self.whose = stays, about, None
        self.link.setText(name)
        self.link.setVisible(link is not None)
        self.setAccessibleName(text)
        self.show()

    def _go(self):
        deed, told = self._deed, self._told
        if self._stays:
            self.link.hide()
            deed()
        elif self.link.text().endswith("…"):
            if deed() is True and told == self._told:  # (else it says something else by now)
                self.hide()
        else:
            self.hide()
            deed()


class FaultsOf(Banner):
    """The banner of a window that shows one thing after another, ``shown()``: what it
    says went wrong with one of them goes with that (``follow``). That it was not saved
    stays said, without the way out, which would save the next one."""

    def __init__(self, shown, parent=None):
        super().__init__(parent)
        self._shown, self._of = shown, None

    def say(self, *args, **kwargs):
        self._of = self._shown()
        super().say(*args, **kwargs)

    def follow(self):
        """Something else may be shown now."""
        if self.about in ("", KEEPING) or self.isHidden() or self._shown() == self._of:
            return
        (self.link if self.about == SAVING else self).hide()


def job_bar(parent=None):
    """The thin line that shows how far some work is, not there while it is
    not known."""
    bar = QProgressBar(parent)
    bar.setTextVisible(False)
    bar.hide()
    return bar


class JobLine(QWidget):
    """What a window is working on, in its foot: ``start(text, stop)``, then
    ``progress(done, total)`` as it goes on, and ``end()``. How far it is also
    shows in ``bar``, one that the window has elsewhere, or else under the words."""

    def __init__(self, parent=None, bar=None):
        super().__init__(parent)
        self.spinner = Spinner(16)
        self.text = ElidedLabel(role="Strong")
        self.text.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        self.far = QLabel()
        self.far.setObjectName("Label")
        self.stop_button = QPushButton(STOP)
        self.stop_button.setAutoDefault(False)  # (Esc stops it, not Enter)
        self.stop_button.clicked.connect(self._ask_to_stop)
        self._row = row = QHBoxLayout()
        row.setSpacing(SPACE_S)
        for widget in (self.spinner, self.text, self.far):
            row.addWidget(widget)
        row.addStretch(1)
        row.addWidget(self.stop_button)
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(SPACE_XS)
        column.addLayout(row)
        self.bar = bar
        if bar is None:
            self.bar = job_bar()
            column.addWidget(self.bar)
        self._stop = None
        self._clock = QTimer(self, interval=1000, timeout=self._say_how_far)
        self._begin("")

    def _begin(self, text):
        self._pace, self._done, self._total, self._said = Pace(), 0, 0, None
        self.text.setFullText(text)
        self._say_how_far()

    def add_action(self, verb, slot):
        """What else than Stop can be done meanwhile ("Continue in the
        background"), a quiet button before that one. Returns it."""
        button = QPushButton(verb)
        button.setObjectName("GhostButton")
        button.setAutoDefault(False)
        button.clicked.connect(lambda: slot())
        self._row.insertWidget(self._row.indexOf(self.stop_button), button)
        return button

    def start(self, text, stop=None):
        """``text`` ("Saving the video") is under way; ``stop()`` is what ends
        it early, if that can be."""
        self._stop = stop
        self._begin(text)
        self.stop_button.setVisible(stop is not None)
        self.stop_button.setEnabled(True)
        self.spinner.show()
        self._clock.start()

    def say(self, text):
        """The work has come to ``text``."""
        if self.stop_button.isEnabled():  # (else it is being stopped, and says that)
            self.text.setFullText(text)

    def progress(self, done, total, said=None):
        """It is at ``done`` of ``total``; ``said`` is how that is told ("42% · about
        2 min left") where the numbers would say nothing."""
        self._done, self._total, self._said = done, total, said
        self._pace.note(done, time.monotonic())
        self._say_how_far()

    def end(self):
        """The work is over: the window says how it went."""
        self._stop = None
        self._clock.stop()
        self.spinner.hide()
        self.bar.hide()

    def _say_how_far(self):
        counted = pill_text("", self._done, self._total, self._pace.left(self._total, time.monotonic()))
        self.far.setText(counted if self._said is None else self._said)
        self.bar.setVisible(bool(self._total))
        self.bar.setRange(0, self._total or 1)
        self.bar.setValue(self._done)

    def _ask_to_stop(self):
        self.text.setFullText("Stopping…")
        self.stop_button.setEnabled(False)
        self._stop()
