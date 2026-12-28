"""
The overview of a pane: all the images of its folder at a glance, as small
pictures in the place of its canvas.

``Overview`` is that page: a bar over the pictures, the grid of them
(ui/picture_grid.py), and with a selection a bar at the foot for what can be
done with it. Which images there are, and in what order, the pane's timeline
says (core/timeline.py), and, of the other frequencies in the folders beside
its own, processing/companions.py.

The pictures come from where a movie takes its own (``pictures`` in
core/playback.py), made in the worker processes; but without colours, as the
values under their pixels (processing/small_pictures.py). They get those here,
so that another colormap, stretch or range is there at once.

``OverviewMixin`` is the pane's side: it opens the overview and closes it.
"""

import logging
import math
import os
import threading
import time
from collections import Counter, OrderedDict, deque
from itertools import islice
from typing import NamedTuple

import numpy as np
from PyQt5 import sip
from PyQt5.QtCore import QSettings, QSize, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QImage
from PyQt5.QtWidgets import (
    QActionGroup,
    QApplication,
    QButtonGroup,
    QLabel,
    QHBoxLayout,
    QMenu,
    QPushButton,
    QSlider,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ..dialogs.form import readable_number
from ..processing.companions import Here, look
from ..processing.composite_sorting import THREE
from ..processing.differences import Against, Beside, NotAlike
from ..processing.image_meta import file_signature
from ..processing.pictures import Look
from ..processing.radial_filter import range_through
from ..processing.series_pool import series_pool
from ..processing.small_pictures import (
    SmallPicture,
    View,
    coloured,
    grid_of,
    norm_of,
    place_shown,
    small_picture,
    the_same_place,
)
from ..ui.controls import Switch
from ..ui.errors import IMAGE_NEEDED, ITSELF_NEEDED, NOT_ON_SERVER
from ..ui.messages import toast
from ..ui.picture_grid import Headings, PictureGrid
from ..ui.styles import SPACE_M, SPACE_S, SPACE_XS, set_hand_cursor
from ..ui.timeline import EPOCH, moment, time_text
from ..ui.widgets import as_typed, empty_note, empty_page, link_button, segmented
from ..utils.saved_settings import saved
from .figure_toolbar import _CanvasBar
from .folder_watch import POLL_MS
from .image_range import RULES, SAME_RANGE_WORDS, around, ends_of, is_known, learn, one_for_all
from .light_curve import spread
from .playback import APART, AT_ONCE, pictures
from .timeline import frequency_names
from .unopened import MOST_IMAGES, Unopened, read_images

logger = logging.getLogger(__name__)

# The settings, and their first values: the longer side of a picture in
# pixels, and whether the frequencies are apart
SIZE, BY_FREQUENCY = ("overview/size", 128), ("overview/by_frequency", True)
SMALLEST, LARGEST, STEP = 96, 320, 16
LEAST = 24  # px, the shorter side of a picture

SETTLE_MS = 200  # after the last change of the size, or of the view, the images are read for it
LOOK_MS = 300  # the images of other frequencies are waited for this long, at first
LOOKING = "Looking for images at other frequencies…"
LONG_S = 1.5  # and once that takes longer than this it waits, in its turn, for the pictures in sight
RANGE_MS = 300  # how often the range of all is found again while images are read
TOLD = 0.02  # it changes by this part of itself at least, till all are read
KNOWN = 4000  # images whose values are kept in short, some 6 kB each
# Bytes: of the pictures kept, but for those in sight, and of those in their colours
PICTURES, PAINTED = 48 << 20, 24 << 20
NAMED = 12  # lines of a tip: the files that are not shown and why, the ranges of a table

# (what the pictures are in the order of; in the menu; its tip)
ORDERS = (
    ("time", "By time", "In the order they were taken"),
    ("peak", "By peak", "The brightest first: by the highest value of each, or of the region the curve in the strip is of"),
    ("change", "By change", "First those whose highest value is furthest from that of the image before"),
)


class _AllHere(Here):
    """The files of this computer, the headers of all of which are read,
    however many there are."""

    most = math.inf


class Table(NamedTuple):
    """The images by frequency and time."""

    paths: list  # [row][column], "" where there is none
    frequencies: list  # of the rows in Hz, the highest first
    seconds: list  # of the columns, since EPOCH; None where no time is known
    facts: dict  # path -> its (seconds, frequency)
    around: object  # the companions.Around with the headers of them, and of those that are left out


def _by_frequency(path, files, cancelled):
    """On a thread: (the Table of the images around ``path``, why there is
    none), those of its own folder being ``files``, the pane's file list; None
    once ``cancelled()``."""
    if files and not os.path.exists(path):  # (it is gone since it was opened)
        path = files[0]
    around = look(path, _AllHere(), cancelled=cancelled)
    if around is None:
        return None
    series, frames = around.series, around.series.frames
    if len(series.frequencies) < 2:
        return None, around.why_alone()
    listed = {os.path.abspath(file): file for file in files}
    folder = os.path.dirname(os.path.abspath(path))
    # (as the pane has them; "" for what its filter leaves out)
    names = [
        listed.get(frame.path, "" if os.path.dirname(frame.path) == folder else frame.path) for frame in frames
    ]
    times = around.by_time()
    if not all(names):  # what is filtered are the times of its own images
        times = [(index, found) for index, found in times if any(frames[i].path in listed for i in found)]
    rows = {frequency: [""] * len(times) for frequency in reversed(series.frequencies)}
    for column, (_index, found) in enumerate(times):
        for i in found:
            rows[series.frequency_of(i)][column] = names[i]
    rows = {frequency: row for frequency, row in rows.items() if any(row)}
    if len(rows) < 2:
        return None, "The file filter leaves the images of one frequency"

    def seconds(index):
        return None if frames[index].time is None else (frames[index].time - EPOCH).total_seconds()

    facts = {name: (seconds(i), series.frequency_of(i)) for i, name in enumerate(names) if name}
    return Table(list(rows.values()), list(rows), [seconds(index) for index, _found in times], facts, around), ""


class _Painted(NamedTuple):
    """A picture in its colours."""

    job: tuple  # what it was made with
    tint: object  # and what it was coloured by
    image: QImage


class Overview(QWidget):
    """The overview of ``pane``. While it is hidden it reads nothing, and
    shows what there is when it is shown again."""

    closed = pyqtSignal(str)  # the user goes back to the image: to this one, "": the pane's own
    # From a thread: what was looked for, and what _by_frequency says of it;
    # what the sky was asked for, and the future of its Place
    _found, _placed = pyqtSignal(object, object), pyqtSignal(object, object)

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
        self._missing = 0  # pictures in sight that are to be made
        self._waits = False  # the first of the pictures wait for it
        self._beside = None  # the differences.Beside of the images in other folders
        self._order = "time"
        self._in_place = None  # the steps, as they were put in that order
        self._dated = set()  # the images whose captions have the date
        self._decimals = 0  # and the digits of a second in all of them
        # How the pictures are made: the pictures.Reading, what of the Look
        # changes the values that are drawn, the differences.Difference they
        # are of, and the small_pictures.View
        self._reading = self._made_in = self._difference = self._view = None
        self._elsewhere = set()  # whose pixels are not those of the view (see _shares_pixels)
        self._sky_asked = None  # what the sky of the view was asked for
        self._jobs = {}  # number -> what makes its picture that way (for PictureStore)
        self._there = OrderedDict()  # the jobs whose pictures there are, the one used last at the end
        self._known = {}  # number -> its SmallPicture without the pixels
        self._ends = {}  # number -> its image_range.Ends, which the range of all is found from
        self._to_know = deque()  # and those still to be read for that
        self._look = self._rule = self._held = self._in_one = None  # the colours (see _take_colours)
        self._norms = {}  # what is drawn in one range -> its norm
        self._painted = OrderedDict()  # number -> its _Painted, the one used last at the end
        self.looked_at = ""  # the image under the mouse, or that the keys came to, in the words of the status line

        settings = QSettings("SolarViewer", "SolarViewer")
        self._wants_table = settings.value(*BY_FREQUENCY, type=bool)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self._build_bar())
        self.grid = PictureGrid(self)
        self._pages = QStackedWidget()
        self._pages.addWidget(self.grid)
        self._none = empty_note("")
        self._filter_button = link_button("Which files…", pane.which_files)
        self._filter_button.setToolTip("Which files of the folder are stepped through")
        self._pages.addWidget(empty_page(self._none, self._filter_button))
        layout.addWidget(self._pages, 1)
        layout.addWidget(self._build_foot())
        self.setFocusProxy(self.grid)

        self.grid.opened.connect(self._open)
        self.grid.selection_changed.connect(self._show_foot)
        self.grid.looked_at.connect(self._say)
        self.grid.moved.connect(self._want)
        self.grid.size_turned.connect(lambda notches: self._size.setValue(self._size.value() + notches))
        self.grid.copy_asked.connect(self._copy_names)
        self.grid.menu_asked.connect(self._show_menu)
        self._settle = QTimer(self, singleShot=True, interval=SETTLE_MS)
        self._settle.timeout.connect(self.follow)
        self._range_soon = QTimer(self, singleShot=True, interval=RANGE_MS)
        self._range_soon.timeout.connect(self._find_ranges)
        self._wait = QTimer(self, singleShot=True, interval=LOOK_MS)
        self._wait.timeout.connect(self._wait_no_more)
        self._foot_soon = QTimer(self, singleShot=True, interval=QApplication.doubleClickInterval())
        self._foot_soon.timeout.connect(self._show_foot)
        self._on = QTimer(self, interval=POLL_MS)
        self._on.timeout.connect(self._look_on)
        self._found.connect(self._take_table, Qt.QueuedConnection)
        self._placed.connect(self._take_sky, Qt.QueuedConnection)
        pictures.made.connect(self._made)
        pictures.cleared.connect(self._forget_values)
        pane.timeline.changed.connect(self._follow_timeline)
        pane.timeline.measured.connect(self._measured)
        self._drawn = pane.canvas.mpl_connect("draw_event", lambda _event: self._settle.start(0))
        pane.one_range.changed.connect(self._follow_range)  # (for which nothing may be drawn)
        set_hand_cursor(self)
        self._offer_ways()
        self._show_foot()

    # --------------------------------------------------------------- the bars
    def _build_bar(self):
        """How they are arranged, in which order, in which range, and how
        large they are."""
        bar = _CanvasBar()
        bar.setObjectName("TopBar")
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(SPACE_M, SPACE_XS, SPACE_M, SPACE_XS)
        layout.setSpacing(SPACE_S)

        self._ways = QButtonGroup(self)
        self._times, self._both = QPushButton("Times"), QPushButton("Times and frequencies")
        for button in (self._times, self._both):
            button.setCheckable(True)
            button.setFocusPolicy(Qt.TabFocus)  # (clicked, it leaves the keys to the pictures)
            self._ways.addButton(button)
        self._times.setChecked(True)
        self._times.setToolTip("The images at the frequency of the one on screen, one after the other")
        self._ways.buttonClicked.connect(self._choose_way)
        layout.addWidget(segmented([self._times, self._both]))

        self._order_button = QPushButton("By time")
        self._order_button.setObjectName("NavButton")
        self._order_button.setProperty("opens", "true")
        self._order_button.setAccessibleName("Order")
        self._order_button.setFocusPolicy(Qt.TabFocus)
        menu = QMenu(self._order_button)
        menu.setToolTipsVisible(True)
        orders = QActionGroup(menu)
        for name, text, tip in ORDERS:
            action = orders.addAction(text)
            action.setCheckable(True)
            action.setChecked(name == self._order)
            action.setToolTip(tip)
            action.triggered.connect(lambda _on, name=name: self._choose_order(name))
            menu.addAction(action)
        self._order_button.setMenu(menu)
        layout.addWidget(self._order_button)

        self._one_range = Switch(SAME_RANGE_WORDS)
        self._one_range.setFocusPolicy(Qt.TabFocus)
        self._one_range.setChecked(self._pane.range_locked)
        self._one_range.toggled.connect(self._pane.set_same_range)
        layout.addWidget(self._one_range)
        layout.addStretch()

        self._left_out = QLabel()
        self._left_out.setObjectName("Meta")
        layout.addWidget(self._left_out)
        self._size = QSlider(Qt.Horizontal)
        self._size.setFocusPolicy(Qt.TabFocus)
        self._size.setAccessibleName("Size of the pictures")
        self._size.setToolTip("The size of the pictures (Ctrl and the mouse wheel)")
        self._size.setFixedWidth(96)
        self._size.setRange(SMALLEST // STEP, LARGEST // STEP)
        self._size.setPageStep(2)
        self._size.setValue(round(saved(*SIZE) / STEP))
        self._size_chosen = QSettings("SolarViewer", "SolarViewer").contains(SIZE[0])  # by the user, now or another time
        self._size.valueChanged.connect(self._resize_pictures)
        layout.addWidget(self._size)
        # What goes first in a narrow pane
        bar.optional = [[self._left_out], [self._size], [self._one_range], [self._order_button]]
        self._bar = bar
        return bar

    def _build_foot(self):
        """What can be done with the selection."""
        foot = _CanvasBar()
        layout = QHBoxLayout(foot)
        layout.setContentsMargins(SPACE_M, SPACE_XS, SPACE_M, SPACE_XS)
        layout.setSpacing(SPACE_S)
        self._count = QLabel()
        self._count.setObjectName("SecondaryText")
        layout.addWidget(self._count)
        # (the button, what it does, why it cannot with the paths selected)
        self._deeds = [
            (link_button("Side by side", self._compare), "Show them beside one another in the panes of a new tab, as this "
             "pane shows its image", self._why_not_compare),
            (link_button("Composite", self._make_composite), "Show them in one picture, each in a colour of its own: "
             "several frequencies, or three times", self._why_no_composite),
            (link_button("Figure…", self._make_figure), "Make a figure of them for a paper or a slide, in the order "
             "they are shown", self.why_no_figure),
            (link_button("Save video…", self._create_video), "Make a video of them, in the order they were taken",
             self._why_no_video),
            (link_button("Copy names", self._copy_names), "Copy the names of their files, a line for each (Ctrl+C)",
             lambda _paths: ""),
        ]
        for button, _tip, _why_not in self._deeds:
            button.setFocusPolicy(Qt.TabFocus)
            layout.addWidget(button)
        layout.addStretch()
        clear = link_button("Clear", lambda: self.grid.select(()))
        clear.setFocusPolicy(Qt.TabFocus)
        clear.setToolTip("Select none of them")
        layout.addWidget(clear)
        # What goes first in a narrow pane: a click beside the pictures, a key and two menus do the same
        by_name = {button.text(): button for button, _tip, _why_not in self._deeds}
        foot.optional = [[clear], [by_name["Copy names"]], [by_name["Save video…"]], [by_name["Figure…"]]]
        self._foot = foot
        return foot

    def _show_foot(self):
        paths = self.selection()
        if paths and self._foot.isHidden() and self.grid.pressed:
            self._foot_soon.start()  # (it would come under the second click of a double-click)
        else:
            self._foot.setVisible(bool(paths))
        self._count.setText(f"{len(paths):,} selected")
        for button, tip, why_not in self._deeds:
            why = why_not(paths)
            button.setEnabled(not why)
            button.setToolTip(why or tip)

    def _show_menu(self, place):
        """The same as a menu, at the mouse."""
        menu = QMenu(self)
        menu.setToolTipsVisible(True)
        menu.setAttribute(Qt.WA_DeleteOnClose)
        for button, _tip, _why_not in self._deeds:
            action = menu.addAction(button.text())
            action.setEnabled(button.isEnabled())
            action.setToolTip(button.toolTip())
            action.triggered.connect(button.click)
        menu.popup(place)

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

    def _take_images(self):
        """Show the images there are."""
        pane = self._pane
        others = pane._file_list is not self._files
        self._steps, self._files = self._images_there(), pane._file_list
        if others:
            if self._files and self._numbers.keys().isdisjoint(self._files):
                self._begin_anew()
            self._jobs.clear()  # (what a difference is of may be another image)
            self.look_for_others(anew=True)
        if not self._waits:
            self._arrange()

    def _begin_anew(self):
        """They are of another folder: nothing is known of them."""
        self._waits = True
        self._wait.start()
        self.grid.arrange(np.empty(0, int), self._picture_size())
        self.grid.set_current(-1)
        for of_images in (self._numbers, self._paths, self._known, self._to_know, self._norms, self._painted):
            of_images.clear()
        self._table, self._why_no_table, self._missing = None, LOOKING, 0
        self._offer_ways()

    def look_for_others(self, anew=False):
        """Find the images of other frequencies, on a thread: ``anew``, or only
        if files came to their folders since, or went."""
        pane, asked, began = self._pane, object(), time.monotonic()
        self._asked, path, files = asked, pane.source_path(), self._files
        known = None if anew or self._table is None else self._table.around
        if not path or pane._is_remote_mode:
            return

        def cancelled():
            """(Asked between the headers.) The same processes make the
            pictures: in a large folder, or on a slow disk, those in sight go
            before the rest of the headers."""
            while self._missing and self._asked is asked and time.monotonic() - began > LONG_S:
                time.sleep(0.02)
            return self._asked is not asked

        def find():
            try:
                same = known is not None and known.up_to_date()
                found = None if same else _by_frequency(path, files, cancelled)
            except Exception:
                logger.exception("The images of other frequencies could not be found")
                found = None, "The images of other frequencies could not be found"
            if not sip.isdeleted(self):
                self._found.emit(asked, found)

        threading.Thread(target=find, name="overview", daemon=True).start()

    def _take_table(self, asked, found):
        if asked is not self._asked:
            return
        self._asked = None
        if found is None:
            return  # (they are the same)
        self._table, self._why_no_table = found
        self._beside = None
        shown, wanted = self._both.isChecked(), self._table is not None and self._wants_table
        # (what the user has begun to work with is not taken away)
        if wanted != shown and (shown or not (self.grid.touched or self.grid.selected)):
            (self._both if wanted else self._times).setChecked(True)
        if self._waits:
            self._wait_no_more()
        elif self._as_table() or shown:
            self._arrange()
        self._offer_ways()

    def _look_on(self):
        """The pane's own folder is watched while it is followed; now and then
        those of the other frequencies are looked at, too."""
        if self._pane.timeline.following and self._table is not None and self._asked is None:
            self.look_for_others()

    def _wait_no_more(self):
        """The pictures are arranged now, by what is known of them."""
        self._wait.stop()
        self._waits = False
        if self._table is None:
            self._times.setChecked(True)
        self._arrange()
        self.grid.centre_on(self._on_screen())

    def _as_table(self):
        """Whether they stand as a table. (One can be chosen and not be there
        yet: that of the folder opened last.)"""
        return self._table is not None and self._both.isChecked()

    def _offer_ways(self):
        self._both.setEnabled(self._table is not None)
        self._both.setToolTip(
            self._why_no_table or "A row for each frequency, a column for each time: what drifts is a diagonal"
        )
        for button in (self._times, self._both):
            # (Tab stops at one button of a group: for Qt at the one that had the keys last)
            button.setFocusPolicy(Qt.TabFocus if button.isChecked() else Qt.NoFocus)
        table = self._as_table()
        self._order_button.setEnabled(not table)
        tip = next(tip for name, _text, tip in ORDERS if name == self._order)
        self._order_button.setToolTip(
            "A table is in the order of time: “Times” has others" if table else f"The order of the pictures. {tip}"
        )
        self._tell_ranges()

    def _tell_ranges(self):
        """The tip of the switch says which range it is: of the table, that of
        each frequency."""
        table = self._as_table()
        of_all = "All the images of a frequency" if table else "All the images"
        lines = [f"{of_all} in one range, so that their brightness can be compared. Off: each in a range of its own"]
        if self._one_range.isChecked():
            rows = frequency_names(self._table.frequencies) if table else [""]
            for (kind, row), norm in sorted(self._norms.items(), key=lambda item: item[0][1]):
                words = f"{readable_number(norm.vmin)} to {readable_number(norm.vmax)} {kind[1]}".strip()
                lines.append(f"{rows[row]}: {words}" if table else f"Now {words}")
        self._one_range.setToolTip(_listed(lines))

    def _choose_way(self, _button):
        self._wants_table = self._both.isChecked()
        QSettings("SolarViewer", "SolarViewer").setValue(BY_FREQUENCY[0], self._wants_table)
        middle = self.grid.steady()
        when = self._time_and_frequency(self._paths[middle])[0] if middle >= 0 else None
        self._arrange()
        if self._order != "time" and not self._wants_table:
            self._show_first()
        else:
            self.grid.centre_on(self._nearest(middle, when))

    def _nearest(self, number, when):
        """The picture ``number``, or if that is not here the one nearest to
        its time ``when``: where one looks stays in sight."""
        if self.grid.cells.holds(number):
            return number
        times = [self._time_and_frequency(self._paths[one])[0] for one in self.grid.cells.numbers.tolist()]
        away = np.array([np.nan if None in (one, when) else abs(one - when) for one in times])
        return int(self.grid.cells.numbers[np.nanargmin(away)]) if np.isfinite(away).any() else self._on_screen()

    def _choose_order(self, name):
        self._order = name
        self._pane.timeline.ask_peaks(name != "time")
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
        text = next(text for name, text, _tip in ORDERS if name == self._order)
        peaks = self._peaks() if self._order != "time" else None
        if peaks is not None and not peaks[1].all():
            text += f" · {peaks[1].mean():.0%}"
        self._order_button.setText(text)
        self._bar.fit()

    def _measured(self):
        """More is known of the images' peaks: once all are, they are in the
        order of that."""
        if self._order == "time" or not self.isVisible():
            return
        self._show_order()
        if self._in_order(self._steps) != self._in_place:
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

    def _arrange(self):
        """Have the pictures of the images there are stand as they are to."""
        table = self._table if self._as_table() else None
        self._suit_size()
        size = self._picture_size()
        if table is not None:
            days = _where_days_change(table.seconds)
            headings = Headings(
                frequency_names(table.frequencies),
                ["—" if when is None else time_text(when, _digits(table.seconds)) for when in table.seconds],
                [f"{moment(when):%Y-%m-%d}" if new else "" for when, new in zip(table.seconds, days)],
            )
            numbers = np.array([[self._number(path) if path else -1 for path in row] for row in table.paths])
            self.grid.arrange(numbers, size, headings)
        else:
            timeline = self._pane.timeline
            steps = self._in_place = self._in_order(self._steps)
            numbers = np.array([self._number(step) for step in steps], int)
            times = [timeline.time_of(step) for step in steps]
            self._dated = set(numbers[_where_days_change(times)].tolist())
            self._decimals = timeline.strip.track.decimals
            self.grid.arrange(numbers, size)
        self._norms.clear()
        self._find_all_ranges()
        count = len(self.grid.cells.numbers)
        self._pages.setCurrentIndex(0 if count else 1)
        if not count:
            self._none.setText(f"No image matches the file filter “{self._pane._file_filter_pattern}”")
        self._say_left_out(self._pane.timeline.left_out if table is None else [])
        self._offer_ways()
        self._mark()
        self._show_foot()
        self._want()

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

    def _mark(self):
        """The image on screen is marked, and seen where they are in the order
        of time."""
        number = self._on_screen()
        if number != self.grid.current:
            self.grid.set_current(number)
            if self._order == "time":
                self.grid.bring_into_sight(number)

    # ------------------------------------------------- how the pictures are made
    def follow(self):
        """The pane was drawn: the pictures are to show its images as it does
        now, the same part of the sky, and as large as they are asked for."""
        pane = self._pane
        if not self.isVisible() or pane.current_image_data is None or pane._nav_axes() is None:
            return
        look, reading = pane.look(pane._shown_display()), pane.reading()._replace(sun=False, grid="")
        made = Look(radial=look.radial, centre=look.centre if look.radial != "off" else None, subtract=look.subtract)
        if (reading, made, pane.difference) != (self._reading, self._made_in, self._difference):
            self._reading, self._made_in, self._difference = reading, made, pane.difference
            self._forget_values()
        self._follow_view()
        self.grid.set_size(self._picture_size())
        self._take_colours(look)
        self._want()

    def _forget_values(self):
        """The values are others now: the images are read another way, or are
        others under the same names."""
        for of_images in (self._jobs, self._known, self._ends, self._norms, self._painted):
            of_images.clear()
        self._find_all_ranges()
        self._want()
        self.grid.refresh()

    def _follow_view(self):
        """The pictures are of what the pane shows of its image, in the size
        asked for."""
        pane, ax = self._pane, self._pane._nav_axes()
        turned, ratio = pane.converted_to()[0] is not None, self.devicePixelRatioF()
        view = View(
            tuple(round(side * ratio) for side in self._picture_size()),
            tuple(map(float, ax.get_xlim())), tuple(map(float, ax.get_ylim())), tuple(pane.current_image_data.shape[:2]),
            () if turned else grid_of(pane._cached_fits_header, pane._cached_csys_record),
        )
        # (turned to another frame no two images have quite the same pixels,
        # and which part of the sky they show its place alone can say)
        if not turned and (self._view is None or view != self._view._replace(sky=None, frame=None)):
            self._take_view(view)
        if turned or self._elsewhere:
            self._seek_sky(view)

    def _take_view(self, view):
        old, self._view = self._view, view
        if old is not None and (old.grid, old.shape) != (view.grid, view.shape):
            self._elsewhere.clear()
        self._jobs.clear()

    def _seek_sky(self, view):
        """Have it found out, in one of the processes, where the pixels of the
        ``view`` are on the sky."""
        pane = self._pane
        asked = pane.imagename, view
        if asked == self._sky_asked:
            return
        self._sky_asked = asked
        future = series_pool.submit(
            place_shown.__module__, place_shown.__name__, pane.imagename, pane._cached_fits_header or {}, max(view.shape)
        )
        future.add_done_callback(lambda done: sip.isdeleted(self) or self._placed.emit(asked, done))

    def _take_sky(self, asked, done):
        if asked != self._sky_asked:
            return  # (another image is on the canvas, or another part of it)
        try:
            sky, frame = done.result()
        except Exception as e:  # (its process ended, say)
            logger.warning(f"The place of {asked[0]} on the sky was not found: {e}")
            sky, frame = "", None
        old, view = self._view, asked[1]._replace(sky=sky, frame=frame)
        turns = old is not None and old.frame and frame and self._goes_on(frame.path, old.frame.path)[0]
        if old is None or not _the_same(old, view, turns):
            self._take_view(view)
            self._want()
            self.grid.refresh()

    def _shares_pixels(self, path):
        """What stands for an image in ``_elsewhere``: those of another folder
        have the same pixels, as a rule, of its own each may have others."""
        folder = os.path.dirname(path)
        return path if folder == os.path.dirname(self._pane.source_path()) else folder

    def _suit_size(self):
        """Till the user chooses a size all the frequencies of a table are in
        sight, if they can be: what drifts through them is seen as one. (With a
        selection the bar at the foot is over the last of them.)"""
        if self._size_chosen:
            return
        steps, usual = range(self._size.minimum(), self._size.maximum()), round(SIZE[1] / STEP)
        if self._as_table():
            rows, room = len(self._table.paths), self.height() - self._bar.sizeHint().height()
            steps = [
                step for step in steps[: usual - steps[0] + 1]
                if self.grid.height_for(rows, self._picture_size(step * STEP)[1]) <= room
            ] or steps[:1]
            usual = steps[-1]
        if usual != self._size.value():
            self._size.blockSignals(True)
            self._size.setValue(usual)
            self._size.blockSignals(False)
            self._settle.start(0)  # (which has the pictures made in it)

    def _picture_size(self, side=None):
        """The width and height of a picture, in the shape of the pane's view."""
        ax, side = self._pane._nav_axes(), side or self._size.value() * STEP
        if ax is None:
            return side, side
        width, height = (abs(end - start) for start, end in (ax.get_xlim(), ax.get_ylim()))
        most = max(width, height)
        return tuple(max(LEAST, round(side * one / most)) for one in (width, height))

    def _resize_pictures(self, value):
        self._size_chosen = True
        QSettings("SolarViewer", "SolarViewer").setValue(SIZE[0], value * STEP)
        self._settle.start(SETTLE_MS)
        self.grid.set_size(self._picture_size())

    def _job(self, number):
        """What makes the picture of an image, None while it is not known yet:
        what a difference is of, or where the sky of the view is."""
        job = self._jobs.get(number)
        if job is None and self._view is not None:
            path, reading, view = self._paths[number], self._reading, self._view
            own, stands_for = self._pane.source_path(), self._shares_pixels(path)
            turns, still = self._goes_on(own, path)
            if view.grid and not still and stands_for not in self._elsewhere:
                if self._pane.timeline.points_elsewhere(own, path):
                    self._note_elsewhere(path)
            if still or view.grid and stands_for not in self._elsewhere:
                view = view._replace(sky=None, frame=None, still=still)
            elif view.sky is None:
                return None
            elif not turns:
                view = view._replace(frame=None)
            if self._difference is not None:
                known, against = self._compared_with(path)
                if not known:
                    return None
                reading = reading._replace(against=against)
            job = small_picture.__module__, small_picture.__name__, path, reading, self._made_in, view
            made = self._picture(job)
            if made is not None and made.elsewhere:  # (it came while none was asked for)
                self._note_elsewhere(path)
                return self._job(number)
            self._jobs[number] = job
        return job

    def _goes_on(self, path, other):
        """How what is seen of the image ``path`` goes on to the ``other``: (whether it
        turns on with the Sun, whether it stays at its pixels for that)."""
        if not self._view.grid:  # (as cut-outs do that are shown in their own coordinates)
            return False, False
        turns, still = self._pane.timeline.go_on(path, other)
        return turns, turns and still

    def _note_elsewhere(self, path):
        """An image has other pixels than the one on the canvas: which part of
        it the pane would show, the sky alone can say."""
        self._elsewhere.add(self._shares_pixels(path))
        if self._view.sky is None:
            self._seek_sky(self._view)

    def _compared_with(self, path):
        """(whether it is known by now, the Against of an image, None for the
        image itself): as the pane compares those it steps through, and those
        of the other folders each with one of its own frequency."""
        pane = self._pane
        if pane.place_in_list(path) >= 0:
            known = pane._known_beside(path)
            return known, pane._against(path, pane.plane, ahead=True) if known else None
        if self._table is None:
            return False, None  # (one of the folder before, which goes in a moment)
        if self._beside is None:
            series = self._table.around.series
            self._beside = Beside([frame.path for frame in series.frames], series)
        other = none = ""
        try:
            other = self._beside.image_for(path, self._difference)
        except NotAlike as e:
            none = str(e)
        return True, Against(self._difference, other, none, file_signature(other) if other else None)

    def _want(self):
        """Have the pictures made that are missing: first those in sight, from
        the middle outwards, then, a few at a time, those a view further, and
        those that the range of all is found from."""
        if self._view is None or not self.isVisible() or self._waits or self._settle.isActive():
            return  # (what is wanted is told once that is settled)
        near = self.grid.in_sight().tolist()
        jobs = [job for job in map(self._job, near) if job is not None]
        missing = self._missing = sum(not self._have(job) for job in reversed(jobs))
        if missing:
            self._pane.timeline.give_way()
        if not self._pane.page.player.playing:
            for number in self._ahead(self._room(near)):
                if missing >= 2 * AT_ONCE:
                    break
                job = self._job(number)
                if job is not None and not self._have(job):
                    jobs.append(job)
                    missing += 1
        pictures.want(self, jobs)

    def _have(self, job):
        """Whether the picture of ``job`` is there: it was used just now, then."""
        picture = self._picture(job)
        if picture is None:
            self._there.pop(job, None)
            return False
        self._there[job] = True
        self._there.move_to_end(job)
        # (it can be one from before, when nothing is known of its image any more)
        self._learn(self._numbers[job[2]], picture)
        return True

    def _learn(self, number, picture):
        """Keep what the ``picture`` of an image tells, but for its pixels: the
        range of all is found from that."""
        if number in self._known or picture.coming or picture.elsewhere:
            return
        self._known[number] = picture._replace(pixels=None)
        if len(self._known) > KNOWN:  # (those in sight stay: all of the folder are read for the range of all)
            del self._known[next((old for old in self._known if not self.grid.sees(old)), number)]
        learn(self._jobs[number], picture)
        self._ends[number] = ends_of(self._jobs[number])
        if self.grid.sees(number) and picture.sample is not None and self._group(number, picture) not in self._norms:
            self._find_ranges()  # (the first of its kind is there: it is not to wait)
        elif not self._range_soon.isActive():
            self._range_soon.start()

    def _room(self, near):
        """How many pictures are kept, those in sight being ``near``."""
        width, height = self._view.size
        return max(len(near), PICTURES // (2 * width * height))

    def _ahead(self, room):
        """Those to be made that are not in sight."""
        yield from self.grid.in_sight(around=1)[:room].tolist()
        if self._one_range.isChecked() and self._held is None:
            while self._to_know and self._to_know[0] in self._ends:
                self._to_know.popleft()
            for number in self._to_know:
                if number not in self._ends and not self._takes_ends(number):
                    yield number

    def _takes_ends(self, number):
        """Whether what the range of all is found from is known of an image, from
        when it was read before, or for the pane."""
        job = self._job(number)
        if job is None or not is_known(job):
            return False
        self._ends[number] = ends_of(job)
        if not self._range_soon.isActive():
            self._range_soon.start()
        return True

    def _made(self, job):
        """A picture is there: one of ours, perhaps."""
        if job[1] != small_picture.__name__:
            return
        number = self._numbers.get(job[2])
        if number is None or job != self._jobs.get(number):
            return
        picture = self._picture(job)
        if picture is None:
            return
        if picture.elsewhere:
            self._note_elsewhere(job[2])
            self._jobs = {n: other for n, other in self._jobs.items() if other[5].sky is not None}
            self._want()
            return
        self._have(job)
        if not self.isVisible():
            return
        self.grid.refresh(number)
        self._want()
        room = self._room(self.grid.in_sight())
        while len(self._there) > room:  # (the values were what most of them were read for)
            pictures.forget(self._there.popitem(last=False)[0])

    @staticmethod
    def _picture(job):
        """The SmallPicture of a job, None while it is not there."""
        picture = pictures.get(job)
        if picture is None or isinstance(picture, SmallPicture):
            return picture
        return SmallPicture(job[2], error=picture.error)  # (its process ended, say)

    # ------------------------------------------------------------- their colours
    def _take_colours(self, look):
        """The colours are those of the ``look`` of the pane. The range is found
        as its own was, for each or for all of them; or it is its own, if it was
        set by hand, which is to be seen in what is on screen."""
        pane, one, rule = self._pane, self._one_range.isChecked(), self._pane.range_rule
        given = pane.range_by_hand or one and rule is None
        # (the image shown can be one there is no difference of, in a look of its own)
        held = pane._shown_display() if given and pane.look_to_come() is None else None
        if rule is None and (look.radial != "off" or look.subtract):
            rule = range_through(look.radial)
            if isinstance(rule, tuple):
                rule = pane.about_the_middle(*rule)
        elif rule is None:
            rule = pane.look(None).range
        colours = Look(look.cmap, look.stretch, look.gamma, paper=look.paper)
        if (colours, rule, held, one) != (self._look, self._rule, self._held, self._in_one):
            self._look, self._rule, self._held, self._in_one = colours, rule, held, one
            self._norms.clear()
            self._find_ranges()
            self.grid.refresh()

    def _follow_range(self):
        """The images are in one range now, or in one each; or what that is found by may be another."""
        on = self._pane.range_locked
        if on != self._one_range.isChecked():
            self._one_range.blockSignals(True)
            self._one_range.setChecked(on)
            self._one_range.blockSignals(False)
        self.follow()

    def _group(self, number, picture):
        """What an image is drawn in one range with: those like it, and in a
        table those of its frequency."""
        return picture.kind, self.grid.cells.where(number)[0] if self._as_table() else 0

    def _find_all_ranges(self):
        """Have the ranges found anew: images all over the list are read first."""
        numbers = self.grid.cells.numbers
        self._to_know = deque(numbers[spread(len(numbers))].tolist() if len(numbers) else ())
        self._find_ranges()

    def _find_ranges(self):
        """The range of each group, from all its images whose values are known.
        While images are read it moves only if it is another one."""
        self._range_soon.stop()
        if self._look is None or not self._one_range.isChecked():
            return
        groups = {}
        for number, picture in self._known.items():
            if picture.sample is not None and self.grid.cells.holds(number):
                groups.setdefault(self._group(number, picture), []).append(picture)
        done, renewed = all(number in self._ends for number in self._to_know), False
        for group, found in groups.items():
            norm, before = self._norm(found, self._range_of_all(group)), self._norms.get(group)
            if before is None or _moved(before, norm) > (0 if done else TOLD):
                self._norms[group] = norm
                renewed = True
        if renewed:
            self._tell_ranges()
            self.grid.refresh()

    def _range_of_all(self, group):
        """The (low, high) that is for all of a ``group``, or what gives it."""
        kind, row = group
        if self._rule not in RULES:
            return self._rule
        steps = self._table.paths[row] if self._as_table() else self._steps  # (in the order of time)
        ends = [self._ends.get(self._numbers.get(step)) for step in steps]
        found = one_for_all([one if one is not None and one.kind == kind[:2] else None for one in ends], self._rule)
        return self._rule if found is None else self._pane.about_the_middle(*found[:2])

    def _norm(self, found, rule=None):
        """The norm of the images ``found`` in one range, by the ``rule``, or that of each."""
        first, rule = found[0], rule or self._rule
        if self._held is not None and self._held[0] == (first.stokes, self._pane.range_unit(first.unit)):
            rule = self._held[1:]
        return norm_of(found, self._look, rule)

    def picture(self, number):
        """(For the grid.) The picture in its colours, None while it is not
        there, or why there is none."""
        job, painted = self._job(number), self._painted.get(number)
        made = self._picture(job) if job is not None else None
        if made is None:  # one of another size stands in for it
            return painted.image if job and painted and _alike(job, painted.job) else None
        if made.left_out:
            why = "Being written" if made.coming else "Cannot be shown" if made.error else ""
            return why or ("No difference" if made.refused else "Blank")
        one = self._one_range.isChecked()
        tint = self._norms.get(self._group(number, made)) if one else (self._look, self._rule, self._held)
        if tint is None:
            return None  # (its range is found in a moment)
        if painted is None or painted.tint is not tint and painted.tint != tint or painted.job != job:
            norm = tint if one else self._norm([made])
            painted = _Painted(job, tint, self._coloured(made, norm))
            self._keep(number, painted)
        return painted.image

    def _coloured(self, made, norm):
        """The QImage of a picture; beside its image is the paper of the plot."""
        pixels = coloured(made, norm, self._look.cmap)
        beside = pixels[..., 3] == 0
        if beside.any():
            pixels[beside] = np.round(np.multiply(self._look.paper[1], 255))
        height, width = pixels.shape[:2]
        pixels = np.ascontiguousarray(pixels)
        return QImage(pixels.data, width, height, 4 * width, QImage.Format_RGBA8888).convertToFormat(QImage.Format_RGB32)

    def _keep(self, number, painted):
        """Keep a picture in its colours, and of those out of sight as many as
        there is room for."""
        self._painted[number] = painted
        self._painted.move_to_end(number)
        room = PAINTED // max(1, painted.image.sizeInBytes())
        for old in list(islice(self._painted, max(0, len(self._painted) - room))):
            if not self.grid.sees(old):
                del self._painted[old]

    def why_none(self, number):
        """(For the grid.) Why there is no picture of an image, "" if there is
        one or it is on its way."""
        job = self._job(number)
        made = self._picture(job) if job is not None else None
        why = made.left_out if made is not None else ""
        return f"{os.path.basename(self._paths[number].rstrip('/'))}: {why}" if why else ""

    def caption(self, number):
        """(For the grid.) What stands under a picture: when it was taken, the
        date too where it changes."""
        path = self._paths[number]
        when = self._pane.timeline.time_of(path)
        if when is None:
            return (os.path.basename(path.rstrip("/")),)
        clock = time_text(when, self._decimals)
        if number not in self._dated:
            return (clock,)
        day = moment(when)
        return f"{day:%Y-%m-%d} {clock}", f"{day:%m-%d} {clock}"

    # ------------------------------------------------------------- what is said
    def _say(self, number):
        """The status line says which image is under the mouse, or that the
        keys came to; -1: none."""
        self.looked_at = self._about(number) if number >= 0 else ""
        self._pane.cursor_readout.refresh()

    def _about(self, number):
        """An image: its name, when and at what frequency it was taken, its peak."""
        path = self._paths[number]
        when, frequency = self._time_and_frequency(path)
        said = [os.path.basename(path.rstrip("/"))]
        if when is not None:
            said.append(f"{moment(when):%Y-%m-%d} {time_text(when, self._decimals)} UTC")
        if frequency is not None:
            said += frequency_names([frequency])
        known = self._known.get(number)
        if known is not None and known.left_out:
            said.append(known.left_out)
        elif known is not None and known.peak is not None:
            said.append(f"peak {readable_number(known.peak)} {known.unit}".strip())
        return " · ".join(said)

    def _time_and_frequency(self, path):
        """Of an image, in seconds and in Hz, each None if it is not known."""
        timeline = self._pane.timeline
        known = self._table.facts.get(path) if self._table is not None else None
        return known or (timeline.time_of(path), timeline.frequency)

    # ------------------------------------------------------ what the user does
    def _open(self, number):
        self.closed.emit(self._paths[number])

    def range_of(self, path):
        """The (vmin, vmax) an image is drawn in here, None if that is not
        known."""
        number = self._numbers.get(path, -1)
        known = self._known.get(number)
        if known is None or known.sample is None or self._look is None or not self.grid.cells.holds(number):
            return None
        norm = self._norms.get(self._group(number, known)) if self._one_range.isChecked() else self._norm([known])
        return norm and (float(norm.vmin), float(norm.vmax))

    def read_selection(self):
        """The images selected, for a figure of them: ([an Unopened of each, in
        the colours it has here], [the (row, column) of each] if they are in a
        table, [the Opened of each that cannot be shown]). The window waits for
        them; raises Cancelled."""
        pane, paths = self._pane, self.selection()
        opened = read_images(pane, [(path, self._to_compare_with(path)) for path in paths])
        there = [one for one in opened if not one.left_out]
        look, one_range = pane.look(pane._shown_display()), self._one_range.isChecked()
        groups = {}
        for one in there:
            group = self._group(self._numbers[one.path], one.values) if one_range else one.path
            groups.setdefault(group, []).append(one)
        images = {}
        for group, alike in groups.items():
            norm = self._norms.get(group) or self._norm([one.values for one in alike])
            for one in alike:
                images[one.path] = Unopened(pane, one, look, norm, others=one_range)
        cells = [self.grid.cells.where(self._numbers[one.path]) for one in there] if self._as_table() else []
        return [images[one.path] for one in there], cells, [one for one in opened if one.left_out]

    def _to_compare_with(self, path):
        """The Against of an image for a difference, looked for if need be."""
        if self._difference is None:
            return None
        known, against = self._compared_with(path)
        return against if known else self._pane._against(path, self._pane.plane)

    def _why_no_composite(self, paths):
        from ..processing.composite import MOST_COLOURS

        if self._pane.compared is not None:
            return ITSELF_NEEDED
        if len(paths) < 2:
            return "Select the images of other frequencies, or of two other times, to show them with it"
        of_each = Counter(self._time_and_frequency(path)[1] for path in paths)
        if len(of_each) == 1:
            return "At most three times can be told apart by colour" if len(paths) > THREE else ""
        if len(of_each) > MOST_COLOURS:
            return f"At most {MOST_COLOURS} frequencies can be told apart by colour"
        return "Select one time of each frequency" if len(paths) > len(of_each) else ""

    def _make_composite(self):
        """The images selected in one picture. The pane goes to one of them, if
        it does not show one: at its own frequency, and near in time."""
        pane, paths = self._pane, self.selection()
        pane.page.player.stop()
        if pane.source_path() not in paths:
            when, frequency = self._time_and_frequency(pane.source_path())

            def away(path):
                known = self._known.get(self._numbers[path])
                why_none = known.left_out if known is not None else self.why_none(self._numbers[path])
                its_time, its_frequency = self._time_and_frequency(path)
                apart = abs(its_time - when) if None not in (when, its_time) else math.inf
                # (one that cannot be shown is the last to go to)
                return bool(why_none), its_frequency != frequency, apart

            pane.close_overview(min(paths, key=away))
            pane.page.player.settle()
            if pane.source_path() not in paths:
                return  # (it was not opened, and the status bar says why)
        pane.composite_with(paths)

    @staticmethod
    def why_no_figure(paths):
        return f"A figure has room for {MOST_IMAGES} images" if len(paths) > MOST_IMAGES else ""

    def _make_figure(self):
        self._pane.window().export_selection(self._pane)

    @staticmethod
    def _why_not_compare(paths):
        from .compare import MAX_PANES

        if len(paths) < 2:
            return "Select another image to compare it with"
        return f"A tab has room for {MAX_PANES} images" if len(paths) > MAX_PANES else ""

    def _compare(self):
        paths, one = self.selection(), self._one_range.isChecked()
        ranges = self._ranges_among(paths) if one else {path: self.range_of(path) for path in paths}
        # (one that is not read yet opens in the range it has by itself, or in the one the user has set)
        unread = None if self._held is not None else (None, None)
        images = [(path, ranges.get(path) or unread) for path in paths]
        self._pane.window().open_side_by_side(self._pane, images, self._pane.range_rule)

    def _ranges_among(self, paths):
        """path -> the (vmin, vmax) in which each of the images at ``paths`` is
        compared with the others of them: one that is found from them alone, as
        in the panes they come to, whatever their frequencies."""
        groups, ranges = {}, {}
        for path in paths:
            known = self._known.get(self._numbers[path])
            if known is not None and known.sample is not None:
                groups.setdefault(known.kind, {})[path] = known
        for alike in groups.values():
            rule, ends = self._rule, [self._ends.get(self._numbers[path]) for path in alike]
            if rule in RULES and None not in ends:
                rule = self._pane.about_the_middle(*around(ends, rule))
            norm = self._norm(list(alike.values()), rule)
            ranges.update(dict.fromkeys(alike, (float(norm.vmin), float(norm.vmax))))
        return ranges

    @staticmethod
    def _why_no_video(paths):
        if len(paths) < 2:
            return "Select more images: a video of one stands still"
        if len({os.path.dirname(path.rstrip("/")) for path in paths}) > 1:
            return "The images of a video are in one folder: select those of one frequency"
        return ""

    def _create_video(self):
        chosen = self.selection()
        ranges = {self.range_of(path) for path in chosen} - {None}
        one = ranges.pop() if self._one_range.isChecked() and len(ranges) == 1 else None
        self._pane.window().show_create_video_dialog(only=chosen, limits=one)

    def _copy_names(self):
        """Copy the names of the images selected; with their folder, where they
        are of several."""
        paths = [path.rstrip("/") for path in self.selection()]
        if not paths:
            return
        apart = len({os.path.dirname(path) for path in paths}) > 1
        names = [os.path.join(os.path.basename(os.path.dirname(path)), os.path.basename(path)) for path in paths]
        QApplication.clipboard().setText("\n".join(names if apart else map(os.path.basename, paths)))
        toast(self._pane, f"Names of {len(paths):,} images copied" if len(paths) > 1 else "Name of the image copied")

    # ------------------------------------------------------ in sight, and gone
    def showEvent(self, event):
        super().showEvent(event)
        self._take_images()
        self.follow()
        self._on.start()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if event.size().height() != event.oldSize().height():
            self._suit_size()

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
        self._range_soon.stop()
        self._on.stop()
        self._painted.clear()
        self._missing = 0
        pictures.want(self, [])

    def close_down(self):
        """The pane is closed: whatever is still to come finds nothing to do."""
        self._asked = None
        for timer in (self._settle, self._range_soon, self._wait, self._foot_soon, self._on):
            timer.stop()
        pictures.want(self, [])
        pictures.made.disconnect(self._made)
        pictures.cleared.disconnect(self._forget_values)
        self._pane.canvas.mpl_disconnect(self._drawn)

    def sizeHint(self):
        return QSize(640, 480)


def _listed(lines):
    """The tip that has a line for each: of many for the first few."""
    more = [f"and {len(lines) - NAMED:,} more"] if len(lines) > NAMED else []
    return "\n".join(lines[:NAMED] + more)


def _alike(job, other):
    """Whether two jobs make the same picture, but for its size."""
    return job[2:5] == other[2:5] and job[5]._replace(size=None) == other[5]._replace(size=None)


def _moved(before, norm):
    """How far the range of a norm is from that of another, as a part of it."""
    span = max(before.vmax - before.vmin, norm.vmax - norm.vmin) or 1.0
    return max(abs(before.vmin - norm.vmin), abs(before.vmax - norm.vmax)) / span


def _the_same(old, new, turns):
    """Whether two views (small_pictures.View) give the same pictures: an image
    a step on in the series is not of quite the same sky, nor, turned to
    another frame, of the same size. ``turns``: from one to the other what is seen
    turns on with the Sun."""
    if old.size != new.size or old.grid != new.grid or not (old.sky and new.sky):
        return old._replace(frame=None) == new._replace(frame=None)
    return the_same_place(old, new if turns else new._replace(frame=None))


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
    ``look_to_come``, ``_nav_axes``, ``_overview_btn``, ``page``, ``place_in_list``, ``plane``, ``range_by_hand``,
    ``range_locked``, ``range_rule``, ``range_unit``, ``reading``, ``refresh_file_list``, ``which_files``,
    ``show_status_message``, ``_shown_display``, ``source_path``, ``timeline``, ``_tool_tips``, ``window``
    """

    _overview = None

    def overview_open(self):
        """Whether the overview is in the place of the canvas."""
        return self._overview is not None and self._canvas_stack.currentWidget() is self._overview

    def looked_at(self):
        """The image that the mouse is over there, or that the keys came to: its name,
        time, frequency and peak; "" for none."""
        return self._overview.looked_at if self.overview_open() else ""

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
            for tool in self._tool_tips:  # (they work on the image)
                tool.triggered.connect(lambda _on: self.close_overview())
        self._canvas_stack.setCurrentWidget(self._overview)
        self._overview.begin()

    def _overview_came_or_went(self, _index):
        shown = self.overview_open()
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
