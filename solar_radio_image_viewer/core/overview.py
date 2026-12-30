"""
The page "All images" of a pane: the images of its folder at a glance, as small
pictures in the place of its canvas.

``Overview`` is that page: a head that says which images these are and how they
stand, the grid of them (ui/picture_grid.py), and a foot with the range they are
in, their size, and with a selection what can be done with it
(core/overview_deeds.py). Which images there are, and in what order, the pane's
timeline says (core/timeline.py), and, of the other frequencies in the folders
beside its own, core/overview_table.py. How the pictures are made, and in which
colours, is in core/overview_pictures.py.

``OverviewMixin`` is the pane's side: it opens the page and closes it.
"""

import logging
import os
import threading
import time

import numpy as np
from PyQt5 import sip
from PyQt5.QtCore import QSettings, QSize, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QImage
from PyQt5.QtWidgets import (
    QActionGroup,
    QApplication,
    QButtonGroup,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QSizePolicy,
    QSlider,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ..dialogs.form import readable_number
from ..processing.fits_io import image_stem
from ..processing.image_meta import observation_time
from ..ui.controls import Choice, Switch, show_state
from ..ui.errors import IMAGE_NEEDED, NOT_ON_SERVER
from ..ui.geometry import COVERED
from ..ui.messages import say, settle_notice
from ..ui.picture_grid import CAPTIONED, Headings, Marks, PictureGrid
from ..ui.popups import note
from ..ui.styles import CONTROL_HEIGHT, SPACE_M, SPACE_S, SPACE_XS, theme_manager
from ..ui.timeline import EPOCH, Bubble, moment, time_text
from ..ui.widgets import as_typed, empty_note, empty_page, link_button, more_button, quiet_button, segmented
from ..utils.saved_settings import saved
from ..utils.words import counted
from .figure_toolbar import _CanvasBar
from .finding import OR, how_chosen, none_left
from .folder_watch import POLL_MS
from .image_range import SAME_RANGE_WORDS, VANISHES
from .overview_deeds import DeedsMixin
from .overview_pictures import COME_MS, RANGE_MS, PicturesMixin
from .overview_table import by_headers, by_names
from .playback import APART, pictures
from .time_page import FittingLabel
from .timeline import frequency_names

logger = logging.getLogger(__name__)

# The settings, and their first values: the longer side of a picture in pixels, one after
# the other and in a table (0 till the user has chosen one: as many are in sight as can be),
# and whether the frequencies are apart
SIZE, TABLE_SIZE, BY_FREQUENCY = ("overview/size", 0), ("overview/table_size", 0), ("overview/by_frequency", False)
SIZES = (6, 8, 10, 12, 14, 16, 20, 24, 28, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320)
USUAL = 128  # px, till there is an image to go by
LEAST = 4  # px, the shorter side of a picture
# To have all of them in sight they are no smaller than this, in rows and in a table; where
# that will not do they are so large and go on out of sight; and of a table all the frequencies
# are in sight, if they can be, no larger than this, for many times to be
IN_ROWS, IN_TABLE, GOES_ON, LONG_TABLE = 32, 32, 64, 64
SAYS_IT = CAPTIONED - 8  # px, the smallest with a caption: its cell is that much wider
LOW = 340  # px: in a lower pane there is no foot while nothing is selected

SETTLE_MS = 200  # after the last change of the size, or of the view, the images are read for it
LOOK_MS = 300  # so long the page is empty while the table that is asked for is found, till it says so
FOUND_MS = 1500  # and so long, at first, it is waited for
LOOKING = "Looking for images at other frequencies…"
LONG_S = 1.5  # and once that takes longer than this it waits, in its turn, for the pictures in sight
NAMED = 12  # lines of a tip: the files that are not shown and why, the ranges of a table
HOVER_MS = 250  # so long the mouse rests on a picture till it says what it is
SEEN = 96  # px: so large it is seen there, where the picture itself is smaller than one with a caption

# (what the pictures are in the order of; its name; what that is; its tip)
ORDERS = (
    ("time", "Earliest first", "as they were taken", "In the order they were taken"),
    ("peak", "Brightest first", "by the highest value of each",
     "By the highest value of each, or of the region the curve in the strip is of"),
    ("change", "Largest change first", "against the image before",
     "First those whose highest value is furthest from that of the image before"),
)
GRID, NONE, READING = 0, 1, 2  # the pages


class _Part:
    """Some widgets of a bar, in sight while they are wanted and there is room for
    them (_CanvasBar.optional). ``changed`` is called when that is otherwise."""

    def __init__(self, *widgets, changed=lambda: None):
        self._widgets, self._wanted, self._room, self._changed = widgets, True, True, changed

    @property
    def wanted(self):
        return self._wanted

    @property
    def lacks_room(self):
        return self._wanted and not self._room

    def setVisible(self, room):
        self._room = room
        self._show()

    def want(self, wanted):
        self._wanted = wanted
        self._show()

    def _show(self):
        for widget in self._widgets:
            widget.setVisible(self._wanted and self._room)
        self._changed()


class _Fitting(FittingLabel):
    """A label as wide as what it says. It says less where there is less room, but the
    shortest of its texts whole."""

    def __init__(self):
        super().__init__(role="Caption", mode=Qt.ElideRight)
        self.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Preferred)

    def minimumSizeHint(self):
        metrics = self.fontMetrics()
        return QSize(metrics.horizontalAdvance((self.fullText(), *self._shorter)[-1]) + 4, metrics.height())


class _Told(Bubble):
    """The bubble beside a picture of the page."""

    WIDE = 360  # px: the peak of a difference, and why there is none, are to be read whole

    def show_beside(self, cell, area, lines, image, pictured):
        """Over the ``cell`` in the ``area`` (QRects of the page) of the pictures, or
        under it, or, where there is room for neither, beside it."""
        self.WIDEST = min(self.WIDE, area.width() - 2 * (SPACE_XS + SPACE_S))
        self.show_at(cell.center(), lines, image, pictured)
        room = area.adjusted(-self.SHADOW, -self.SHADOW, self.SHADOW, self.SHADOW)
        x, over, under = self.x(), cell.top() - SPACE_XS + self.SHADOW - self.height(), cell.bottom() + SPACE_XS - self.SHADOW
        if over >= room.top():
            y = over
        elif under + self.height() <= room.bottom():
            y = under
        else:
            left, right = cell.left() - SPACE_XS + self.SHADOW - self.width(), cell.right() + SPACE_XS - self.SHADOW
            x = right if right + self.width() <= room.right() or left < room.left() else left
            y = max(room.top(), min(cell.center().y() - self.height() // 2, room.bottom() - self.height()))
        self.move(x, y)


class Overview(PicturesMixin, DeedsMixin, QWidget):
    """The page of ``pane``. While it is hidden it reads nothing, and shows what
    there is when it is shown again."""

    closed = pyqtSignal(str)  # the user goes back to the image: to this one, "": the pane's own
    # From a thread: what was looked for, what overview_table says of it, and whether that is all;
    # what the sky was asked for, and the future of its Place
    _found, _placed = pyqtSignal(object, object, bool), pyqtSignal(object, object)

    def __init__(self, pane):
        super().__init__()
        self.setMinimumSize(1, 1)  # (it takes the room of the canvas, and asks for no more)
        self.setProperty(APART, True)
        self._pane = pane
        self._paths, self._numbers = [], {}  # the images, each by a number of its own, which it keeps
        self._steps = None  # the timeline's, that are shown
        self._files = None  # the pane's file list they are of
        self._table, self._why_no_table = None, LOOKING
        self._asked = None  # what stands for the look at the folders that goes on
        self._waits = False  # the first of the pictures wait for it
        self._order = "time"
        self._in_place = None  # the steps, as they were put in that order
        self._standing = np.empty(0, int), None, False  # what PictureGrid.arrange was told, but for the size
        self._in_time = []  # the numbers of the images in the order of time, of a table those of each row
        self._seconds = np.empty(0)  # when each was taken, by its number (NaN: not known)
        self._days = False  # they are of several days
        self._dated = set()  # the images whose captions have the date
        self._decimals = 0  # and the digits of a second in all of them
        self._setup_pictures()
        self._told, self._larger = -1, None  # the picture that the bubble is of; (it, what makes it larger)
        self.looked_at = ""  # the image under the mouse, or that the keys came to, in the words of the status line

        self._wants_table = saved(*BY_FREQUENCY)
        # The side of the pictures, and what the user has chosen for it, now or another time
        self._chosen = {name: min(max(saved(name, none), none), SIZES[-1]) for name, none in (SIZE, TABLE_SIZE)}
        self._side = self._chosen[SIZE[0]] or USUAL
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self._build_head())
        self.grid = PictureGrid(self)
        self._pages = QStackedWidget()
        self._pages.addWidget(self.grid)
        self._none = empty_note("")
        self._filter_button = link_button("Which files…", pane.which_files)
        self._filter_button.setToolTip("Which files of the folder are stepped through")
        self._pages.addWidget(empty_page(self._none, self._filter_button))
        self._pages.addWidget(empty_note("Reading when the images at the other frequencies were taken…"))
        layout.addWidget(self._pages, 1)
        layout.addWidget(self._build_foot())
        self.setFocusProxy(self.grid)
        self._bubble = _Told(self)

        self.grid.opened.connect(self._open)
        self.grid.selection_changed.connect(self._selected)
        self.grid.looked_at.connect(self._say)
        self.grid.moved.connect(self._want)
        self.grid.moved.connect(self._tell_again)
        self.grid.size_turned.connect(self._resize_by)
        self.grid.copy_asked.connect(self._copy_names)
        self.grid.menu_asked.connect(self._show_menu)
        self.grid.typed.connect(self._find)

        def timer(ms, does, once=True):
            one = QTimer(self, singleShot=once, interval=ms)
            one.timeout.connect(does)
            return one

        self._settle = timer(SETTLE_MS, self.follow)
        self._range_soon = timer(RANGE_MS, self._find_ranges)
        self._colour_soon = timer(0, self._colour_on)
        self._come_soon = timer(COME_MS, self._show_come)
        self._wait = timer(LOOK_MS, self._wait_on)
        self._foot_soon = timer(QApplication.doubleClickInterval(), self._show_foot)
        self._tell_soon = timer(HOVER_MS, self._show_bubble)
        self._on = timer(POLL_MS, self._look_on, once=False)
        self._timers = (
            self._settle, self._range_soon, self._colour_soon, self._come_soon, self._wait, self._foot_soon,
            self._tell_soon, self._on,
        )
        self._found.connect(self._take_table, Qt.QueuedConnection)
        self._placed.connect(self._take_sky, Qt.QueuedConnection)
        pictures.made.connect(self._made)
        pictures.cleared.connect(self._forget_values)
        pane.timeline.changed.connect(self._follow_timeline)
        pane.timeline.measured.connect(self._measured)
        self._drawn = pane.canvas.mpl_connect("draw_event", lambda _event: self._settle.start(0))
        pane.one_range.changed.connect(self._follow_range)  # (for which nothing may be drawn)
        self._offer_ways()
        self._show_foot()

    # --------------------------------------------------------------- the bars
    @staticmethod
    def _bar_of(bar, spare):
        """The layout of a ``bar``. What stands at its end is so much wider on that side than its words, which
        are to end where the pictures do."""
        layout = QHBoxLayout(bar)
        bar.setFixedHeight(CONTROL_HEIGHT + 2 * SPACE_XS + 1)  # (with its line: the pictures stay, whatever comes and goes in it)
        layout.setContentsMargins(SPACE_M, SPACE_XS, SPACE_M - spare, SPACE_XS)
        layout.setSpacing(SPACE_S)
        return layout

    def _build_head(self):
        """Which images these are; how they stand and in which order, and whether
        they are in one range."""
        head = self._bar = _CanvasBar()
        head.setObjectName("TopBar")
        layout = self._bar_of(head, 2)
        self._title = QLabel()
        self._title.setObjectName("Strong")
        self._from_to = _Fitting()
        self._all_files = link_button("All files", lambda: self._pane.set_file_filter("*"))
        self._all_files.setFocusPolicy(Qt.TabFocus)
        self._all_files.setToolTip("Go through all the images of the folder again")
        self._left_out = QLabel()
        self._left_out.setObjectName("Caption")
        for widget in (self._title, self._from_to, self._all_files, self._left_out):
            layout.addWidget(widget)
        layout.addStretch()

        ways = QButtonGroup(self)
        self._times, self._both = QPushButton("By time"), QPushButton("By time and frequency")
        for button in (self._times, self._both):
            button.setCheckable(True)
            button.setFocusPolicy(Qt.TabFocus)  # (clicked, it leaves the keys to the pictures)
            ways.addButton(button)
        self._times.setChecked(True)
        self._times.setToolTip("The images at the frequency of the one on screen, one after the other")
        self._ways = segmented([self._times, self._both])
        self._ways.chosen.connect(self._choose_way)
        layout.addWidget(self._ways)
        menu = QMenu()
        menu.setToolTipsVisible(True)
        self._order_button = Choice(ORDERS[0][1], menu=menu)
        self._order_button.setAccessibleName("Order")
        orders = QActionGroup(menu)
        for name, text, what, tip in ORDERS:
            action = orders.addAction(text)
            action.setCheckable(True)
            action.setChecked(name == self._order)
            action.setToolTip(tip)
            note(action, what)
            action.triggered.connect(lambda _on, name=name: self._choose_order(name))
            menu.addAction(action)
        layout.addWidget(self._order_button)
        self._one_range = Switch(SAME_RANGE_WORDS)
        self._one_range.setFocusPolicy(Qt.TabFocus)
        self._one_range.setChecked(self._pane.range_locked)
        self._one_range.toggled.connect(self._pane.set_same_range)
        layout.addSpacing(SPACE_XS)
        layout.addWidget(self._one_range)

        self._ways_part, self._order_part = _Part(self._ways), _Part(self._order_button)
        self._all_files_part, self._one_range_part = _Part(self._all_files), _Part(self._one_range)
        # What goes first in a narrow pane: the switch is on the page Display, too, the times and the number at the strip
        head.optional = [
            [self._left_out], [self._one_range_part], [self._all_files_part], [self._from_to], [self._order_part], [self._title],
        ]
        return head

    def _build_foot(self):
        """The range they are in, or what can be done with those selected; and how
        large they are."""
        foot = self._foot = _CanvasBar()
        layout = self._bar_of(foot, 10)
        self._range_said, self._more = _Fitting(), _Fitting()
        self._use_log = link_button("Use the Log stretch", lambda: self._pane.choose_stretch("log"))
        self._use_log.setFocusPolicy(Qt.TabFocus)
        self._use_log.setToolTip(f"The highest value of all is more than {VANISHES} times that of most images")
        self._count = QLabel()
        self._count.setObjectName("Strong")
        self._clear = quiet_button("Clear", lambda: self.grid.select(()))
        self._clear.setFocusPolicy(Qt.TabFocus)
        self._clear.setToolTip("Select none of them")
        self._more.setTexts("Ctrl+click or drag to select several", "Ctrl+click for several", "")
        deeds = [deed.button for deed in self._make_deeds()]
        self._rest = more_button("")  # (a menu of the deeds that there is no room for)
        self._rest.setToolTip("More that can be done with them")
        self._rest.setFocusPolicy(Qt.TabFocus)
        menu = self._rest.menu()
        menu.aboutToShow.connect(lambda: self._fill_menu(menu, [part.lacks_room for part in self._deed_parts]))
        for widget in (self._range_said, self._use_log, self._count, *deeds, self._rest, self._clear, self._more):
            layout.addWidget(widget)
        layout.addStretch()

        self._fit_button = quiet_button("Fit all", self._fit_all)
        self._fit_button.setToolTip("As large as they can be with all of them in sight, or all the frequencies")
        self._smaller = quiet_button("Smaller", lambda: self._resize_by(-1))
        self._smaller.setToolTip("Smaller pictures (Ctrl and the mouse wheel)")
        self._larger_button = quiet_button("Larger", lambda: self._resize_by(1))
        self._larger_button.setToolTip("Larger pictures (Ctrl and the mouse wheel)")
        self._size = QSlider(Qt.Horizontal)
        self._size.setAccessibleName("Size of the pictures")
        self._size.setToolTip("The size of the pictures (Ctrl and the mouse wheel)")
        self._size.setFixedWidth(96)
        self._size.setRange(0, len(SIZES) - 1)
        self._size.setPageStep(2)
        self._size.valueChanged.connect(lambda at: self._choose_size(SIZES[at]))
        for widget in (self._fit_button, self._smaller, self._size, self._larger_button):
            widget.setFocusPolicy(Qt.TabFocus)
            layout.addWidget(widget)

        self._range_part, self._log_part = _Part(self._range_said), _Part(self._use_log)
        self._selected_part, self._more_part = _Part(self._count, self._clear), _Part(self._more)
        self._deed_parts = [_Part(button, changed=self._offer_rest) for button in deeds]
        self._fit_part, size = _Part(self._fit_button), _Part(self._smaller, self._size, self._larger_button)
        by_name = {button.text(): [part] for button, part in zip(deeds, self._deed_parts)}
        # What goes first in a narrow pane
        foot.optional = [[self._fit_part], [self._more_part], [size]] + [by_name[name] for name in (
            "Copy names", "Step only through these", "Save video…", "Save figure…", "Composite", "Side by side", "Show it",
        )]
        return foot

    def _offer_rest(self):
        self._rest.setVisible(any(part.lacks_room for part in self._deed_parts))

    def _selected(self):
        """Others are selected."""
        if self._foot.isHidden() and self.grid.pressed:
            self._foot_soon.start()  # (it would come under the second click of a double-click)
        else:
            self._show_foot()

    @property
    def empty(self):
        """Whether there is no image to show."""
        return self._pages.currentIndex() == NONE

    def _has_foot(self):
        """There is none without a picture, and in a low pane only for those selected."""
        return not self.empty and (self.height() >= LOW or bool(self.grid.selected))

    def _show_foot(self):
        """What can be done with those selected, or else the range they are in."""
        paths = self.selection()
        count = len(paths)
        self._foot.setVisible(self._has_foot())
        self._count.setText(f"{count:,} selected")
        self._show_deeds(paths)
        for deed, part in zip(self._deeds, self._deed_parts):
            part.want(count in deed.of)
        self._selected_part.want(count > 0)
        self._more_part.want(count == 1)
        self._range_part.want(not count)
        self._tell_ranges()
        _fit_anew(self._foot)
        self._pane.keep_foot_free()

    def foot_height(self):
        """How high the bar under the pictures is, 0 if there is none."""
        return self._foot.sizeHint().height() if self._has_foot() else 0

    # ------------------------------------------------------- the images there are
    def _number(self, path):
        number = self._numbers.get(path)
        if number is None:
            number = self._numbers[path] = len(self._paths)
            self._paths.append(path)
        return number

    def selection(self):
        """The paths of the images selected, in the order they are shown in."""
        chosen = self.grid.selected
        return [self._paths[number] for number in self.grid.cells.numbers.tolist() if number in chosen] if chosen else []

    def _images_there(self):
        """The images there are, in the order of time: those along the
        timeline, but the file list's while the planes of a cube are on that."""
        timeline = self._pane.timeline
        return self._pane._file_list if timeline.along_planes else timeline.steps

    def _peaks(self):
        """What is known of the peaks of ``_images_there()`` (PaneTimeline.peaks())."""
        timeline = self._pane.timeline
        return None if timeline.along_planes else timeline.peaks()

    def _follow_timeline(self):
        """The image on screen, or the images there are, may be others."""
        if not self.isVisible():
            return
        if self._images_there() is not self._steps or self._pane._file_list is not self._files:
            self._take_images()
        else:
            self._mark()
            self._tell_title()
            self._offer_ways()

    def _take_images(self):
        """Show the images there are."""
        pane = self._pane
        others = pane._file_list is not self._files
        self._steps, self._files = self._images_there(), pane._file_list
        if others:
            if self._files and self._numbers.keys().isdisjoint(self._files):
                self._begin_anew()
            self._forget_jobs()  # (what a difference is of may be another image)
            self.look_for_others(anew=True)
        if not self._waits:
            self._arrange()

    def _begin_anew(self):
        """They are of another folder: nothing is known of them."""
        self.grid.arrange(np.empty(0, int), self._picture_size())
        self.grid.set_current(-1)
        self.grid.set_marks(Marks())
        for of_images in (
            self._numbers, self._paths, self._in_time, self._known, self._ends, self._to_know, self._ranges, self._broken,
            self._painted, self._fresh, self._line, self._late, self._come,
        ):
            of_images.clear()
        self._table, self._why_no_table = None, LOOKING
        self._waits = self._wants_table
        if self._waits:
            self._pages.setCurrentIndex(GRID)
            self._wait.start(LOOK_MS)
        else:
            self._times.setChecked(True)
        self._offer_ways()

    # ------------------------------------------- those of the other frequencies
    def look_for_others(self, anew=False):
        """Find the images of other frequencies, on a thread: by their names, which
        takes no time, and then by their headers. ``anew``, or only if files came
        to their folders since, or went."""
        pane, asked, began = self._pane, object(), time.monotonic()
        self._asked, path, files = asked, pane.source_path(), self._files
        known = None if anew or self._table is None else self._table.around
        if not path or pane._is_remote_mode:
            return
        seen = observation_time(pane.current_header, path)

        def cancelled():
            """(Asked between the headers.) The same processes make the
            pictures: in a large folder, or on a slow disk, those in sight go
            before the rest of the headers."""
            while self._line and self._asked is asked and time.monotonic() - began > LONG_S:
                time.sleep(0.02)
            return self._asked is not asked

        def tell(found, last):
            if not sip.isdeleted(self):
                self._found.emit(asked, found, last)

        def find():
            found = None
            try:
                if known is not None and known.up_to_date():
                    tell(None, True)
                    return
                if known is None:
                    found = by_names(path, files, seen, lambda: self._asked is not asked)
                    tell(found, False)
                tell(by_headers(path, files, cancelled), True)
            except Exception:
                logger.exception("The images of other frequencies could not be found")
                tell(found or (None, "The images of other frequencies could not be found"), True)

        threading.Thread(target=find, name="overview", daemon=True).start()

    def _take_table(self, asked, found, last):
        """``found``, by overview_table: None where they are the same, or the names do not say it."""
        if asked is not self._asked:
            return
        if last:
            self._asked = None
        if found is not None and (last or found[0] is not None):
            self._table, self._why_no_table = found
            self._beside = None
            if self._both.isChecked() and not self._waits:
                if self._table is None:  # (it was asked for, or there are fewer images now)
                    self._times.setChecked(True)
                    if self._steps:  # (without an image the page says why)
                        say(self._pane, self._why_no_table)
                self._arrange()
        if self._waits:
            self._wait_no_more()
        self._offer_ways()
        self._tell_title()

    def _look_on(self):
        """The pane's own folder is watched while it is followed; now and then
        those of the other frequencies are looked at, too."""
        if self._pane.timeline.following and self._table is not None and self._asked is None:
            self.look_for_others()

    def _wait_on(self):
        """The table is not there yet: that is said, for a while."""
        if self._pages.currentIndex() == READING:
            self._wait_no_more()
        else:
            self._pages.setCurrentIndex(READING)
            self._wait.start(FOUND_MS - LOOK_MS)

    def _wait_no_more(self):
        """The pictures are arranged now, by what is known of them."""
        self._wait.stop()
        self._waits = False
        (self._both if self._table is not None and self._wants_table else self._times).setChecked(True)
        self._arrange()
        self.grid.centre_on(self._on_screen())

    def _as_table(self):
        """Whether they stand as a table. (One can be asked for and not be there yet.)"""
        return self._table is not None and self._both.isChecked()

    def _offer_ways(self):
        """By time and frequency they stand where there are several frequencies; and in an
        order of their own by time alone, if there is more than one."""
        there, several = self._table is not None, self._pane.timeline.several_frequencies
        self._ways_part.want(there or several)
        why_not = "" if there or self._asked is not None else self._why_no_table
        self._both.setEnabled(not why_not)
        self._both.setToolTip(why_not or "A row for each frequency, a column for each time: what drifts is a diagonal")
        self._order_part.want(not self._both.isChecked() and len(self._steps or ()) > 1)
        self._order_button.setToolTip(next(tip for name, _text, _what, tip in ORDERS if name == self._order))
        _fit_anew(self._bar)

    def _choose_way(self, _which):
        self._wants_table = self._both.isChecked()
        QSettings("SolarViewer", "SolarViewer").setValue(BY_FREQUENCY[0], self._wants_table)
        if self._pages.currentIndex() == GRID and self._wants_table == (self._standing[1] is not None):
            return  # (so they stand)
        middle = self.grid.steady()
        when = self._time_and_frequency(self._paths[middle])[0] if middle >= 0 else None
        self._arrange()
        if self._order != "time" and not self._wants_table:
            self._show_first()
        elif middle >= 0:
            self.grid.centre_on(self._nearest(middle, when))

    def _nearest(self, number, when):
        """The picture ``number``, or if that is not here the one nearest to
        its time ``when``: where one looks stays in sight."""
        if self.grid.cells.holds(number):
            return number
        times = [self._time_and_frequency(self._paths[one])[0] for one in self.grid.cells.numbers.tolist()]
        away = np.array([np.nan if None in (one, when) else abs(one - when) for one in times])
        return int(self.grid.cells.numbers[np.nanargmin(away)]) if np.isfinite(away).any() else self._on_screen()

    # ------------------------------------------------------------- their order
    def _choose_order(self, name):
        self._order = name
        self._show_order()
        self._arrange()
        self._show_first()

    def _show_first(self):
        """What the order brings to the front is to be seen; in that of time
        it is the image on screen."""
        if self._order == "time":
            self.grid.centre_on(self._on_screen())
        else:
            self.grid.verticalScrollBar().setValue(0)

    def _show_order(self):
        """The button says which order it is, and how far the images are
        measured for it."""
        text = next(text for name, text, _what, _tip in ORDERS if name == self._order)
        peaks = self._peaks() if self._order != "time" else None
        if peaks is not None and not peaks[1].all():
            text += f" · {peaks[1].mean():.0%}"
        self._order_button.setText(text)
        _fit_anew(self._bar)

    def _measured(self):
        """More is known of the images' peaks: once all are, they are in the
        order of that."""
        if not self.isVisible():
            return
        self._tell_marks()
        if self._order == "time":
            return
        self._show_order()
        if not self._both.isChecked() and self._in_order(self._steps) != self._in_place:
            self._arrange()
            self._show_first()

    def _in_order(self, steps):
        """``steps`` in the order chosen: in that of time as long as what they
        are ordered by is not known."""
        peaks = self._peaks() if self._order != "time" else None
        if peaks is None or not peaks[1].all():
            return steps
        by = peaks[0] if self._order == "peak" else np.abs(np.diff(peaks[0], prepend=np.nan))
        return [steps[place] for place in np.argsort(-np.nan_to_num(by, nan=-np.inf), kind="stable")]

    # -------------------------------------------------------- where they stand
    def _arrange(self):
        """Have the pictures of the images there are stand as they are to."""
        table = self._table if self._as_table() else None
        if table is None and self._both.isChecked():  # (it is asked for, and being found)
            self._pages.setCurrentIndex(READING)
            self._offer_ways()
            return
        if table is not None:
            days, self._decimals = _where_days_change(table.seconds), _digits(table.seconds)
            headings = Headings(
                frequency_names(table.frequencies),
                ["—" if when is None else time_text(when, self._decimals) for when in table.seconds],
                [f"{moment(when):%Y-%m-%d}" if new else "" for when, new in zip(table.seconds, days)],
            )
            numbers = np.array([[self._number(path) if path else -1 for path in row] for row in table.paths])
            self._standing, self._in_time = (numbers, headings, False), [row[row >= 0] for row in numbers]
            times = np.broadcast_to(np.array(table.seconds, float), numbers.shape)
        else:
            steps = self._in_place = self._in_order(self._steps)
            numbers = np.array([self._number(step) for step in steps], int)
            times = [self._time_of(step) for step in steps]
            days = _where_days_change(times)
            self._days = np.count_nonzero(days) > 1
            self._dated = set(numbers[days].tolist()) if self._days else set()
            self._decimals = self._pane.timeline.strip.track.decimals
            self._standing = numbers, None, steps is self._steps and None not in times
            self._in_time = [np.array([self._number(step) for step in self._steps], int)]
        self._seconds = np.full(len(self._paths), np.nan)
        self._seconds[numbers[numbers >= 0]] = np.array(times, float)[numbers >= 0]
        for of_these in (self._ranges, self._broken, self._fresh, self._outstanding):
            of_these.clear()
        (numbers, headings, named), was_empty = self._standing, self.empty
        self._pages.setCurrentIndex(GRID if numbers.size else NONE)
        if self.empty != was_empty:
            self._foot.setVisible(self._has_foot())  # (first: how large they can be goes by the room that is left)
            self.layout().activate()
            self._pane.cursor_readout.refresh()  # (what can be done now)
        self._suit_size()
        was_there = self.grid.cells.holds(self.grid.current)
        self.grid.arrange(numbers, self._picture_size(), headings, named)
        self._find_all_ranges()
        self._offer_one_range()
        if self.empty:
            self._none.setText(self._why_none())
        self._say_left_out(self._pane.timeline.left_out if table is None else [])
        self._tell_title()
        self._offer_ways()
        self._mark(anew=not was_there)
        self._tell_marks()
        self._show_foot()
        self._want()

    def _why_none(self):
        """What is said in the place of the pictures if there are none."""
        chosen = self._pane.files_chosen()
        return none_left(chosen) if chosen else "The images of this folder are gone"

    def _tell_title(self):
        """Which images these are: how many, of which frequency, and from when to when."""
        count, line, table = len(self.grid.cells.numbers), self._pane.timeline, self._table if self._as_table() else None
        self._title.setText(counted(count, "image"))
        chosen = "" if line.along_planes else self._pane.files_chosen()
        if table is not None:
            what, times = f"{len(table.frequencies)} frequencies", table.seconds
        else:
            steps, frequency = self._steps or (), self._time_and_frequency(self._pane.source_path())[1]
            what = "".join(frequency_names([frequency] if frequency else []))
            times = [self._time_of(step) for step in (*steps[:1], *steps[-1:])]
        said = _from_to([when for when in times if when is not None])
        named = ("only those chosen" if OR in chosen else how_chosen(chosen)) if chosen else ""
        # (one after the other a little shorter: "All files" stands beside what is said)
        forms = [(named, what, one) for one in said] + [(named, said[-1])] if named else []
        forms += [(what, one) for one in said] + [(one,) for one in said] + [(said[-1].removesuffix(" UTC"),)]
        texts = [text for text in dict.fromkeys(", ".join(filter(None, form)) for form in forms) if text]
        self._from_to.setTexts(*texts or [""])
        self._all_files_part.want(bool(chosen))
        _fit_anew(self._bar)

    def _say_left_out(self, files):
        """That some files of the folder have no picture here, and why."""
        self._left_out.setText(f"{len(files):,} not shown" if files else "")
        self._left_out.setToolTip(as_typed(_listed(files)))
        self._bar.fit()

    def _on_screen(self):
        """The number of the image on screen, or -1."""
        pane, images = self._pane, self._images_there()
        place = (pane if pane.timeline.along_planes else pane.timeline).place_on_screen()
        return self._numbers.get(images[place], -1) if 0 <= place < len(images) else -1

    def _mark(self, anew=False):
        """The image on screen is marked, and seen where they are in the order
        of time. ``anew``: it had no picture till now, as with a file filter."""
        number = self._on_screen()
        if number != self.grid.current or anew:
            self.grid.set_current(number)
            if self._order == "time":
                self.grid.bring_into_sight(number)

    def _tell_marks(self):
        """The brightest is marked, of a table that of each frequency, and those that
        seem broken: on the strip they are the same."""
        line, word, highest, apart = self._pane.timeline, "Brightest", (), ()
        if self._as_table():
            word = word if self._pane.difference is None else "Highest"
            for row, numbers in enumerate(self._in_time):
                if row not in self._outstanding and self._ends.of(numbers)["kind"].all():
                    self._outstanding[row] = self._stand_out(numbers.tolist())
            highest, apart = (frozenset().union(*those) for those in list(zip(*self._outstanding.values())) or ((), ()))
            if self._one_range.isChecked():  # (those left out of it are found before all of a row are read)
                apart = apart.union(*self._broken.values())
        elif self._steps is line.steps and len(self._steps) > 2:
            track, word = line.strip.track, line.highest_word
            highest, apart = (
                [self._numbers[self._steps[at]] for at in those if 0 <= at < len(self._steps)]
                for those in ((track.highest,), track.apart)
            )
        self.grid.set_marks(Marks(frozenset(highest), word, frozenset(apart), "Broken?"))

    def _stand_out(self, numbers):
        """({the brightest}, those that seem broken) of the images of a frequency."""
        broken, its = self._seem_broken(numbers), self._ends.of(numbers)
        there = zip(numbers, its["kind"].tolist(), its["peak"].tolist())
        peaks = {number: peak for number, kind, peak in there if kind > 0 and number not in broken}
        return {max(peaks, key=peaks.get)} if len(peaks) > 2 else set(), broken

    # ------------------------------------------------------- how large they are
    def _setting(self):
        """The setting of their size, as they stand."""
        return (TABLE_SIZE if self._as_table() else SIZE)[0]

    def _picture_size(self, side=None):
        """The width and height of a picture, in the shape of the pane's view."""
        ax, side = self._pane._nav_axes(), side or self._side
        if ax is None:
            return side, side
        width, height = (abs(end - start) for start, end in (ax.get_xlim(), ax.get_ylim()))
        most = max(width, height)
        return tuple(max(LEAST, round(side * one / most)) for one in (width, height))

    def _suit_size(self, soon=0):
        """They are as large as the user has chosen, or till then so that all are in sight."""
        self._fits = self._all_in_sight()
        side = self._chosen[self._setting()] or self._fits
        if side != self._side:
            self._side = side
            self._settle.start(soon)  # (which has the pictures made in it)
        self._tell_size()

    def _all_in_sight(self):
        """The side at which all of them are in sight, or as many as can be."""
        numbers, headings, named = self._standing
        if not numbers.size:
            return USUAL

        def fits(side, captioned=False):
            return self.grid.all_fit(self._picture_size(side), numbers, headings, named, captioned)

        if headings is not None:
            whole = _largest(IN_TABLE, SIZES[-1], lambda side: all(fits(side)))
            return whole or _largest(SIZES[0], LONG_TABLE, lambda side: fits(side)[1]) or SIZES[0]
        # (that each says when it was taken goes before their size)
        whole = _largest(SAYS_IT, SIZES[-1], lambda side: fits(side, captioned=True)[1])
        return whole or named and _largest(IN_ROWS, SIZES[-1], lambda side: fits(side)[1]) or GOES_ON

    def _tell_size(self):
        self._size.blockSignals(True)
        self._size.setValue(min(range(len(SIZES)), key=lambda at: abs(SIZES[at] - self._side)))
        self._size.blockSignals(False)
        self._smaller.setEnabled(self._side > SIZES[0])
        self._larger_button.setEnabled(self._side < SIZES[-1])
        self._fit_part.want(bool(self._chosen[self._setting()]) and self._fits != self._side)
        _fit_anew(self._foot)

    def _choose_size(self, side):
        """The user has them so large from now on, 0: as they all are in sight."""
        name, settings = self._setting(), QSettings("SolarViewer", "SolarViewer")
        self._chosen[name] = side
        if side:
            settings.setValue(name, side)
        else:
            settings.remove(name)
        self._suit_size(SETTLE_MS)
        self.grid.set_size(self._picture_size())

    def _resize_by(self, steps):
        """So many sizes larger, or smaller."""
        others = [size for size in SIZES if size > self._side] if steps > 0 else [size for size in SIZES[::-1] if size < self._side]
        if others:
            self._choose_size(others[min(abs(steps), len(others)) - 1])

    def _fit_all(self):
        self._choose_size(0)
        self.grid.centre_on(self._on_screen())

    # ------------------------------------------------------------- what is said
    def _follow_range(self):
        """The images are in one range now, or in one each; or what that is found by may be another."""
        show_state(self._one_range, self._pane.range_locked)
        self.follow()

    def _offer_one_range(self):
        """The switch is here while the inspector is away, whose page Display has it."""
        wanted = not self.empty and self._pane.page.inspector.isHidden()
        if wanted != self._one_range_part.wanted:
            self._one_range_part.want(wanted)

    def _tell_ranges(self):
        """In which range they are; and where the quiet Sun cannot be seen in it what shows it."""
        (texts, tip), before = self._words_for_range(), (self._range_said.fullText(), self._log_part.wanted)
        short = texts[-1].partition(": ")[2]
        self._range_said.setTexts(*dict.fromkeys([*texts, short[:1].upper() + short[1:], ""]))
        self._range_said.setToolTip(tip)
        self._log_part.want(not self.grid.selected and self._quiet_vanishes())
        table = self._as_table()
        of_all = "All the images of a frequency" if table else "All the images"
        self._one_range.setToolTip(
            f"{of_all} in one range, so that their brightness can be compared. Off: each in a range of its own"
        )
        if table:
            self._tell_marks()
        if (self._range_said.fullText(), self._log_part.wanted) != before:  # (it is asked for whenever more is known)
            _fit_anew(self._foot)

    def _words_for_range(self):
        """([what is said of the range of the pictures, the longest first], what more there is to say)."""
        if self._held is not None:
            (_stokes, unit), *span = self._held
            return [f"Range: set by hand, {_span(span, unit)}", "Range: set by hand"], "It is that of the image on screen"
        if not self._one_range.isChecked():
            return ["Range: each its own"], "“Same range for all images” has them all in one"
        known, count = np.count_nonzero(self._ends.of(self._to_know)["kind"]), len(self._to_know)
        whole = "Range: one for each frequency" if self._as_table() else "Range: one for all"
        if known < count:
            return [f"{whole}, from {known:,} of {count:,} images so far", whole], "It holds those that are read by now"
        ranges, table = sorted(self._ranges.items(), key=lambda item: item[0][1]), self._as_table()
        spans = [_span((its.low, its.high), kind[1]) for (kind, _row), its in ranges]
        broken = sorted(set().union(*self._broken.values()), key=self._paths.__getitem__)
        apart, tips = "", [] if table else ["It holds the range that each of them has by itself"]
        if broken:
            names = [self._called(number) for number in broken]
            apart = f" · 1 left out: {names[0]}" if len(broken) == 1 else f" · {len(broken):,} left out"
            tips.append(f"Left out, as {'it seems' if len(broken) == 1 else 'they seem'} broken: {', '.join(names[:NAMED])}")
        if table:
            names = frequency_names(self._table.frequencies)
            spans = [f"{names[row]}: {span}" for ((_kind, row), _its), span in zip(ranges, spans)]
        elif len(spans) == 1:
            return [f"{whole}, {spans[0]}{apart}", f"{whole}, {spans[0]}", whole], "\n".join(tips)
        return [f"{whole}{apart}", whole], "\n".join([*tips, _listed(spans)])  # (each kind of image has its own unit)

    def _called(self, number):
        """An image in few words: when it was taken, or what stands beside and over it in a table."""
        headings = self._standing[1]
        if headings is None:
            its = self.caption(number)
            return its[0 if self._pane.timeline.own_part(self._paths[number]) else -1]
        row, column = self.grid.cells.where(number)
        return f"{headings.rows[row]} {headings.columns[column]}"

    def row_name(self, number):
        """(For the grid.) When the first image of a row was taken."""
        when = self._time_of(self._paths[number], own=True)
        if when is None:
            return ""
        day = moment(when)
        return f"{day.day} {day:%b %H:%M}" if self._days else time_text(when, self._decimals)

    def caption(self, number):
        """(For the grid.) What stands under a picture: when it was taken, the
        date too where it changes."""
        path = self._paths[number]
        when = self._time_of(path, own=True)
        if when is None:
            return (os.path.basename(path.rstrip("/")),)
        clock, own = time_text(when, self._decimals), self._pane.timeline.own_part(path)
        if own:  # (one of several taken then)
            return f"{clock} {own}", image_stem(own), clock
        if number not in self._dated:
            return (clock,)
        day = moment(when)
        return f"{day:%Y-%m-%d} {clock}", f"{day:%m-%d} {clock}", clock

    def _say(self, number):
        """The status line says which image is under the mouse, or that the
        keys came to, and once one stays there a bubble beside it; -1: none."""
        self.looked_at = self._about(number) if number >= 0 else ""
        self._pane.cursor_readout.refresh()
        self._told = number
        says_it = self.grid.captioned or self._as_table() and not self._small()
        if number < 0 or number != self.grid.under and says_it:  # (the keys came to it)
            self._hide_bubble()
        elif self._bubble.isVisible():
            self._show_bubble()
        else:
            self._tell_soon.start()

    def _tell_again(self):
        """More is known of the picture that the bubble is of, or it has other colours or another place."""
        if self._bubble.isVisible():
            self._show_bubble()

    def _small(self):
        """Whether they are so small that they say nothing themselves."""
        return max(self.grid.picture_size) < CAPTIONED

    def _hide_bubble(self):
        self._told, self._larger = -1, None
        self._tell_soon.stop()
        self._bubble.hide()

    def _show_bubble(self):
        """What the picture is, and where it is small a larger one of it."""
        number = self._told
        if number < 0 or self._pages.currentIndex() != GRID or not self.grid.sees(number):
            self._hide_bubble()
            return
        larger = self._seen_larger(number) if self._small() else None
        cell = self.grid.place_of(number).translated(self._pages.pos())
        self._bubble.show_beside(cell, self._pages.geometry(), self._lines(number), larger, larger is not None)

    def _lines(self, number):
        """What there is to say of an image, a fact in each line."""
        path, marks = self._paths[number], self.grid.marks
        when, frequency = self._time_and_frequency(path)
        name = os.path.basename(path.rstrip("/"))
        said = [name if when is None else f"{moment(when):%Y-%m-%d} {time_text(when, self._decimals)} UTC"]
        said += [name] * bool(self._pane.timeline.own_part(path))  # (its time is that of others, too)
        said += (text[:1].upper() + text[1:] for text in self._its_peak(number))  # (a reason can begin small)
        if frequency is not None:
            said += frequency_names([frequency])
        if number in marks.apart:
            said.append("Left out of the scale: it seems broken")
        elif number in marks.highest:
            itself = " of the images themselves" if self._pane.difference is not None else " of these"
            said.append(f"The {marks.word.lower()}{' at this frequency' if self._as_table() else itself}")
        return said + ["The image on screen"] * (number == self.grid.current)

    def _seen_larger(self, number):
        """The picture of an image as large as the bubble has it, and till it is made the
        small one, or an empty frame; None where there will be none."""
        job, empty = self._job(number), QImage(1, 1, QImage.Format_RGB32)
        empty.fill(QColor(theme_manager.palette["window"]))
        if job is None:
            return empty
        size = tuple(round(side * self.devicePixelRatioF()) for side in self._picture_size(SEEN))
        self._larger = number, (*job[:5], job[5]._replace(size=size))
        made = self._picture(self._larger[1])
        if made is None:
            self._go_on()
            image = self.picture(number)  # (or why there is none)
            return empty if image is None else None if isinstance(image, str) else image
        if made.elsewhere:
            self._lies_elsewhere(made.path)
            return empty
        if made.left_out:
            return None
        its = self._ranges.get(self._group(number, made)) if self._one_range.isChecked() else self._range([made])
        return empty if its is None else self._coloured(made, its.norm)

    def _larger_wanted(self):
        """The larger picture is asked for before all others."""
        return [self._larger[1]] if self._larger is not None and self._picture(self._larger[1]) is None else []

    def _show_larger(self, number, job):
        """Whether what was made is that of the bubble, which has it then."""
        if self._larger != (number, job):
            return False
        self._show_bubble()
        self._go_on()
        return job != self._jobs.get(number)

    def _its_peak(self, number):
        """[the highest value of an image, or why there is none], as far as that is known. Of a
        difference its own: the strip has those of the images themselves."""
        known = self._known.get(number)
        if known is None or not known.left_out and known.peak is None:
            return []
        of = f"of the {self._pane.difference_name()} " if known.compared is not None else ""
        return [known.left_out or f"Peak {of}{readable_number(known.peak)} {known.unit}".strip()]

    def _about(self, number):
        """An image: its name, when and at what frequency it was taken, its peak."""
        path = self._paths[number]
        when, frequency = self._time_and_frequency(path)
        said = [os.path.basename(path.rstrip("/"))]
        if when is not None:
            said.append(f"{moment(when):%Y-%m-%d} {time_text(when, self._decimals)} UTC")
        if frequency is not None:
            said += frequency_names([frequency])
        said += (text.replace("Peak", "peak", 1) for text in self._its_peak(number))
        return " · ".join(said)

    def _time_of(self, path, own=False):
        """When an image was taken, in seconds, None if that is not known (``own``: not
        that of the one before it, at which it stands: see timeline.Line)."""
        pane = self._pane
        when = pane.timeline.time_of(path, own)
        if when is None and self._steps == [path] == [pane.source_path()]:  # (the strip goes through its channels)
            its = pane.plane_shown().time or observation_time(pane.current_header, path)
            when = its and (its - EPOCH).total_seconds()
        return when

    def _time_and_frequency(self, path):
        """Of an image, in seconds and in Hz, each None if it is not known."""
        known = self._table.facts.get(path) if self._table is not None else None
        return known or (self._time_of(path, own=True), self._frequencies([path])[0])

    def _frequencies(self, paths):
        """That of each of these images, in Hz, None if it is not known: of a cube that of the
        channel shown. (Asked at each step of a drag over thousands.)"""
        facts = self._table.facts if self._table is not None else {}
        own = self._pane.plane_shown().frequency or self._pane.timeline.frequency
        return [facts[path][1] if path in facts else own for path in paths]

    # ------------------------------------------------------ what the user does
    def _open(self, number):
        self.closed.emit(self._paths[number])

    def _find(self, typed):
        """A time begins to be typed, or a number: the card that finds an image goes on with it."""
        self._hide_bubble()
        self._pane.find_image()
        self._pane._finder.search.setText(typed)

    # ------------------------------------------------------ in sight, and gone
    def showEvent(self, event):
        super().showEvent(event)
        self._pane.timeline.ask_peaks(True)
        self._take_images()
        self.follow()
        self._on.start()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._offer_one_range()  # (the inspector has come, or gone)
        if self._foot.isHidden() == self._has_foot():
            self._show_foot()
        self._suit_size(SETTLE_MS)
        self.grid.set_size(self._picture_size())

    def begin(self):
        """It was opened: at the image on screen, and with the images there are
        by now. (Shown again with its tab it is where the user left it.)"""
        self.grid.centre_on(self._on_screen())
        self.look_again()

    def look_again(self):
        """Files may have come to the folders since, or gone."""
        self._pane.refresh_file_list()
        if self._asked is None:
            self.look_for_others()

    def hideEvent(self, event):
        """Nothing is read for a page that nobody sees."""
        super().hideEvent(event)
        self._say(-1)
        self._pane.timeline.ask_peaks(False)
        self._range_soon.stop()
        self._on.stop()
        for of_pictures in (self._painted, self._fresh, self._late, self._line):
            of_pictures.clear()
        pictures.want(self, [])

    def close_down(self):
        """The pane is closed: whatever is still to come finds nothing to do."""
        self._asked = None
        for timer in self._timers:
            timer.stop()
        pictures.want(self, [])
        pictures.made.disconnect(self._made)
        pictures.cleared.disconnect(self._forget_values)
        self._pane.canvas.mpl_disconnect(self._drawn)

    def sizeHint(self):
        return QSize(640, 480)


def _fit_anew(bar):
    """The ``bar`` holds other things: how much room they need is not known."""
    bar._needs.clear()
    bar.fit()


def _largest(low, high, fits):
    """The largest whole number from ``low`` to ``high`` that ``fits``, None if not
    even the first does: where one fits those below it do."""
    if not fits(low):
        return None
    while low < high:
        middle = (low + high + 1) // 2
        low, high = (middle, high) if fits(middle) else (low, middle - 1)
    return low


def _span(ends, unit):
    """``−27.3 to 21,300 Jy/beam``"""
    return f"{readable_number(ends[0])} to {readable_number(ends[1])} {unit}".strip()


def _listed(lines):
    """The tip that has a line for each: of many for the first few."""
    more = [f"and {len(lines) - NAMED:,} more"] if len(lines) > NAMED else []
    return "\n".join(lines[:NAMED] + more)


def _from_to(times):
    """From when to when the ``times`` (seconds, in their order) go, the longest way to say it first."""
    if not times:
        return [""]
    first, last = moment(times[0]), moment(times[-1])
    if last.date() == first.date():
        clocks = " to ".join(dict.fromkeys(time_text(when) for when in (times[0], times[-1])))
        return [f"{first:%Y-%m-%d} {clocks} UTC", f"{clocks} UTC"]
    if first.year == last.year:
        return [" to ".join(f"{when.day} {when:%b %H:%M}" for when in (first, last)) + " UTC"]
    return [" to ".join(f"{when.day} {when:%b %Y}" for when in (first, last))]


def _where_days_change(times):
    """Of ``times`` (seconds, None where not known), whether each has another
    date than the one before; the first has."""
    days = np.array([np.nan if when is None else when // 86400 for when in times])
    known = np.flatnonzero(~np.isnan(days))
    changes = np.zeros(len(days), bool)
    changes[known] = np.diff(days[known], prepend=np.nan) != 0
    return changes


def _digits(times):
    """The digits of a second that tell ``times`` apart, as on the timeline."""
    from ..ui.timeline import _decimals

    known = sorted(when for when in times if when is not None)
    return _decimals(np.array(known)) if len(known) > 1 else 0


class OverviewMixin:
    """The overview in the place of the canvas.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``about_the_middle``, ``_against``, ``canvas``, ``_canvas_stack``, ``compared``, ``composite_with``,
    ``converted_to``, ``current_image_data``, ``difference``, ``_file_filter_pattern``, ``_file_list``, ``go_to_file``,
    ``image_on_screen``, ``imagename``, ``_is_remote_mode``, ``keep_range_switch``, ``_known_beside``, ``look``,
    ``look_to_come``, ``_nav_axes``, ``noise_box``, ``_overview_btn``, ``page``, ``place_in_list``, ``plane``,
    ``range_by_hand``, ``range_locked``, ``range_rule``, ``range_unit``, ``reading``, ``refresh_file_list``,
    ``show_status_message``, ``_shown_display``, ``source_path``, ``timeline``, ``_tool_tips``, ``which_files``,
    ``window``
    """

    _overview = None
    overview_asked = 0  # how often it was, for who closes it later

    def overview_open(self):
        """Whether the overview is in the place of the canvas."""
        return self._overview is not None and self._canvas_stack.currentWidget() is self._overview

    def looked_at(self):
        """The image that the mouse is over there, or that the keys came to: its name,
        time, frequency and peak; "" for none."""
        return self._overview.looked_at if self.overview_open() else ""

    def overview_empty(self):
        """Whether it is open, and there is no image to show."""
        return self.overview_open() and self._overview.empty

    def selected_in_overview(self):
        """The paths of the images selected in the overview, while it is open."""
        return self._overview.selection() if self.overview_open() else []

    def why_no_figure(self):
        """Why there can be no figure of them, "" if there can."""
        return self._overview.why_no_figure(self.selected_in_overview())

    def read_selected(self):
        """See Overview.read_selection."""
        return self._overview.read_selection()

    def why_no_overview(self):
        """Why there can be none of the images stepped through, "" if there
        can."""
        return IMAGE_NEEDED if self.current_image_data is None else NOT_ON_SERVER if self._is_remote_mode else ""

    def toggle_overview(self):
        """The overview, or the image again."""
        if self.overview_open():
            self.close_overview()
            return
        why = self.why_no_overview()
        if why:
            self.show_status_message(why)
            return
        if self._overview is None:
            self._overview = Overview(self)
            self._overview.closed.connect(self.close_overview)
            self._canvas_stack.addWidget(self._overview)
            self._canvas_stack.currentChanged.connect(self._overview_came_or_went)
            for tool in self._tool_tips:  # (they work on the image; where to look is for all the pictures)
                tool.triggered.connect(lambda _on: self.close_overview())
        self.overview_asked += 1
        self._canvas_stack.setCurrentWidget(self._overview)
        self._overview.begin()

    def keep_foot_free(self):
        """What is said over the pictures stands above the buttons under them, also what was
        said before they came (of the example, that stays until it is closed)."""
        self._canvas_stack.setProperty(COVERED, self._overview.foot_height() if self.overview_open() else 0)
        settle_notice(self)

    def _overview_came_or_went(self, _index):
        shown = self.overview_open()
        self.keep_foot_free()
        if shown:
            self.noise_box.stop_moving()  # (there is no box in sight to be dragged)
        # (who gives the keys back to the image means the pictures, then)
        self.canvas.setFocusProxy(self._overview.grid if shown else None)
        self.canvas.setFocus()
        self.cursor_readout.forget()  # (of what was under the pointer; the status line says what can be done now)
        self._refresh_overview_button()

    def close_overview(self, path=""):
        """The canvas again, with the image ``path`` if another was picked. If
        that is not there any more the overview stays."""
        if not self.overview_open():
            return
        another = path and path != self.image_on_screen()[0]
        if another and not os.path.exists(path):
            self.show_status_message(f"{os.path.basename(path.rstrip('/'))} is not there any more")
            self._overview.look_again()
            return
        self._canvas_stack.setCurrentIndex(1)
        if another:
            if self.place_in_list(path) >= 0 and not self.timeline.along_planes:
                self.page.player.go_to(self, path)
            else:
                self.go_to_file(path)

    def _refresh_overview_button(self):
        """The strip's button for all images is as the overview is."""
        why, shown = self.why_no_overview(), self.overview_open()
        does = "The image again" if shown else "The images of the folder at a glance, as small pictures"
        self._overview_btn.setEnabled(not why)
        self._overview_btn.setChecked(shown)
        self._overview_btn.setToolTip(why or f"{does} (O)")
