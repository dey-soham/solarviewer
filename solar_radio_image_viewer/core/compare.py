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

import logging
import os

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
from PyQt5.QtGui import QColor, QKeySequence, QPainter, QPalette
from PyQt5.QtWidgets import (
    QAction,
    QActionGroup,
    QApplication,
    QFrame,
    QGraphicsOpacityEffect,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QShortcut,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..processing.differences import in_words
from ..processing.regions import STATISTICS
from ..tools.image_stats import IMAGE_STATISTICS, IN_A_REGION, IN_AN_IMAGE, IN_THE_BOX, names_of
from ..ui.activity import FRAME_MS, begin_activity
from ..ui.busy import busy, is_busy
from ..ui.controls import Switch
from ..ui.geometry import COVERED
from ..ui.icons import icon, set_icon
from ..ui.indicator import paint_ring, spin_now
from ..ui.styles import CONTROL_SMALL, _qt_deleted, set_hand_cursor, set_tone, theme_manager
from ..ui.widgets import (
    ScrollPage,
    as_typed,
    discard,
    kicker_row,
    link_button,
    toggle_row,
    with_widest_digits,
)
from ..utils.saved_settings import saved
from .compare_sync import (
    FRAME_NAMES,
    PaneSync,
    SyncPopover,
    apart,
    format_angle,
    frame_kind,
    has_steps,
    sync_button,
)
from .header import PageHeader, clock_text, without_spacecraft
from .image_range import share_anew
from .playback import Player
from .region_commands import is_region_file
from .status_line import PaneValues
from .timeline import timeline_shown

logger = logging.getLogger(__name__)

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


# The pages of the inspector for one image, and the pane's attribute with each
PAGES = (
    ("Display", "display_page"),
    ("Measure", "measure_page"),
    ("Time", "time_page"),
    ("Info", "info_page"),
    ("Layers", "layers_page"),
)
PANES = "Panes"  # the one of all of them, with more than one slot

# How wide the inspector is, as it was left last, and between what it can be
INSPECTOR_WIDTH = "main/inspector_width"
INSPECTOR_PAGE = "main/inspector_page"
INSPECTOR_SHOWN = "main/inspector_shown"
WIDTH, NARROWEST, WIDEST = 336, 300, 440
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
    there yet, a draw now being of the old picture at the new size."""
    timer = getattr(pane, "_plot_timer", None)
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
    clock = ""
    if "T" in time:
        clock = time.split("T", 1)[1][:8]
    elif " " in time:
        clock = time.split(" ", 1)[1][:8]
    compared = pane.compared_on_screen()
    if compared is not None:
        clock = in_words(compared).clocks or clock
    if clock:
        words.append(clock)
    return " · ".join(words)


def pane_words(pane):
    """What the image of ``pane`` is, the time first: "13:26:41 · 110.74 MHz"."""
    return " · ".join(without_spacecraft(part) for part in reversed(pane_caption(pane).split(" · ")))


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
        self._full = text
        self.setToolTip(as_typed(tip or text))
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


class _Caption(_Name):
    """What is said beside the name of a pane's image, all of it before the
    name has any room. Where that is not enough it leaves out its first
    parts: the time of day, at its end, is what tells a series' images
    apart. The whole of it, or more, is its tooltip."""

    def __init__(self, parent=None):
        super().__init__("Meta", parent)

    def sizeHint(self):
        metrics = self.fontMetrics()
        return QSize(metrics.horizontalAdvance(with_widest_digits(metrics, self._full)) + 4, metrics.height())

    def minimumSizeHint(self):
        return self.sizeHint()

    def _shortened(self, metrics, room):
        shown = self._full
        while metrics.horizontalAdvance(shown) > room and " · " in shown:
            shown = shown.partition(" · ")[2]
        return metrics.elidedText(shown, Qt.ElideLeft, room)


class _Words(_Caption):
    """What a pane's image is, over it: all of it before the name of its file
    has any room. Where that is not enough it leaves out its last parts: the time
    of day, at its beginning, is what tells a series' images apart."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("PaneName")

    def _shortened(self, metrics, room):
        shown = self._full
        while metrics.horizontalAdvance(shown) > room and " · " in shown:
            shown = shown.rpartition(" · ")[0]
        return metrics.elidedText(shown, Qt.ElideRight, room)


def _repolish(widget):
    widget.style().unpolish(widget)
    widget.style().polish(widget)


def _stats_table(rows, letters):
    """A table of ``rows`` with a column per pane, headed by the panes'
    letters, in the KeyValue role; as tall as its rows."""
    table = QTableWidget(len(rows), 1 + len(letters))
    table.setObjectName("KeyValue")
    table.verticalHeader().setVisible(False)
    table.setHorizontalHeaderLabels([""] + list(letters))
    table.setEditTriggers(QTableWidget.NoEditTriggers)
    table.setSelectionMode(QTableWidget.NoSelection)
    table.setFocusPolicy(Qt.NoFocus)
    table.setShowGrid(False)
    header = table.horizontalHeader()
    header.setSectionResizeMode(0, header.ResizeToContents)
    for column in range(1, 1 + len(letters)):
        header.setSectionResizeMode(column, header.Stretch)
    table.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    table.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    row_height = table.fontMetrics().height() + 8
    for row, label in enumerate(rows):
        table.setItem(row, 0, QTableWidgetItem(label))
        for column in range(1, 1 + len(letters)):
            item = QTableWidgetItem("—")
            item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            table.setItem(row, column, item)
        table.setRowHeight(row, row_height)
    table.setFixedHeight(row_height * len(rows) + header.sizeHint().height() + 2 * table.frameWidth())
    table.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
    return table


class ComparePanel(QWidget):
    """The inspector's Compare tab: the panes of the page, and what is
    done to all of them at once."""

    def __init__(self, page, parent=None):
        super().__init__(parent)
        self._page = page
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 16, 14, 16)
        layout.setSpacing(20)

        # The panes
        block = QWidget()
        block_layout = QVBoxLayout(block)
        block_layout.setContentsMargins(0, 0, 0, 0)
        block_layout.setSpacing(10)
        row, self.panes_meta = kicker_row("Panes", "")
        block_layout.addWidget(row)
        self._rows = QVBoxLayout()
        self._rows.setContentsMargins(0, 0, 0, 0)
        self._rows.setSpacing(4)
        block_layout.addLayout(self._rows)
        layout.addWidget(block)

        # The display of every pane
        block = QWidget()
        block_layout = QVBoxLayout(block)
        block_layout.setContentsMargins(0, 0, 0, 0)
        block_layout.setSpacing(10)
        row, _aside = kicker_row("Display", "")
        block_layout.addWidget(row)
        self.full_axes_switch = Switch()
        self.full_axes_switch.setToolTip(
            "Show every pane's plot with its ticks and labels; off, each pane is "
            "the image alone"
        )
        self.full_axes_switch.toggled.connect(page.set_full_axes)
        self.colorbar_switch = Switch()
        self.colorbar_switch.setToolTip(
            "Show a colorbar under every pane's image, marked with the ends of its range"
        )
        self.colorbar_switch.toggled.connect(page.set_colorbar)
        # Every pane's own overlay switches at once; on while all panes have it
        self.overlay_switches = {}
        self._following = False
        for name, tip in (
            ("solar_disk", "Draw the solar disk on every pane"),
            ("grid", "Draw the coordinate grid on every pane"),
            ("sun_grid", "Draw the Sun's longitudes and latitudes on every pane"),
            ("scale_bar", "Draw a scale bar and a compass on every pane"),
        ):
            switch = Switch()
            switch.setToolTip(tip)
            switch.toggled.connect(
                lambda on, name=name: self._following or page.set_overlay(name, on)
            )
            self.overlay_switches[name] = switch
        switches = QGridLayout()
        switches.setContentsMargins(0, 0, 0, 0)
        switches.setHorizontalSpacing(6)
        switches.setVerticalSpacing(6)
        for index, (switch, label) in enumerate((
            (self.full_axes_switch, "Axes"),
            (self.colorbar_switch, "Colorbar"),
            (self.overlay_switches["solar_disk"], "Solar disk"),
            (self.overlay_switches["grid"], "Coordinate grid"),
            (self.overlay_switches["sun_grid"], "Sun grid"),
            (self.overlay_switches["scale_bar"], "Scale bar"),
        )):
            switch.setText(label)
            switches.addWidget(toggle_row(switch), index // 2, index % 2)
        block_layout.addLayout(switches)
        apply_row = QHBoxLayout()
        apply_row.setContentsMargins(0, 0, 0, 0)
        apply_row.setSpacing(8)
        self.apply_hint = QLabel("Colormap, stretch, gamma, range, overlays")
        self.apply_hint.setObjectName("Hint")
        self.apply_hint.setWordWrap(True)  # (gives way, rather than widening the tab)
        apply_row.addWidget(self.apply_hint)
        apply_row.addStretch()
        self.apply_button = link_button("Apply to all panes", page.apply_display_to_all)
        self.apply_button.setToolTip(
            "Give every pane the active pane's colormap, stretch, gamma and "
            f"overlays, and its range where the Stokes product and unit match.\n{OWN_COLOURS}"
        )
        apply_row.addWidget(self.apply_button)
        block_layout.addLayout(apply_row)
        layout.addWidget(block)

        # The statistics of every pane: the region's, the image's
        self._region_block, self._region_layout, self._region_hint = self._stats_block(
            "Region", "Draw a rectangle or ellipse on a pane: the panes following it take it too"
        )
        layout.addWidget(self._region_block)
        self._image_block, self._image_layout, self._image_hint = self._stats_block(
            "Image", "Loads with the images"
        )
        layout.addWidget(self._image_block)
        self._region_table = self._image_table = None
        self._letters = None  # of the panes the tables have a column for
        layout.addStretch()

    @staticmethod
    def _stats_block(title, hint):
        """The block, its layout, and the hint that stands there until its table does."""
        block = QWidget()
        block_layout = QVBoxLayout(block)
        block_layout.setContentsMargins(0, 0, 0, 0)
        block_layout.setSpacing(10)
        row, _aside = kicker_row(title, "")
        block_layout.addWidget(row)
        label = QLabel(hint)
        label.setObjectName("Hint")
        label.setWordWrap(True)
        block_layout.addWidget(label)
        return block, block_layout, label

    def refresh_stats(self):
        """The tables again, a column per pane, from each pane's own tables."""
        page = self._page
        if page.layout_size == 1:
            return  # (this page is not there then, and tables take a while)
        letters = [page.letter(pane) for pane in page.panes]
        # (the names and the order of the page Measure, of what every image has)
        of_region = [key for key in IN_A_REGION if key in STATISTICS]
        of_image = [key for key in (*IN_AN_IMAGE, *IN_THE_BOX) if key in IMAGE_STATISTICS]
        if letters != self._letters:
            # (made anew at each image of a series they would take longer than it does)
            for old in (self._region_table, self._image_table):
                if old is not None:
                    discard(old)
            self._region_table = _stats_table(names_of(of_region).values(), letters)
            self._image_table = _stats_table(names_of(of_image).values(), letters)
            self._region_layout.addWidget(self._region_table)
            self._image_layout.addWidget(self._image_table)
            self._letters = letters
        for table, hint, keys, own in (
            (self._region_table, self._region_hint, of_region, lambda pane: (pane.stats_table,)),
            (self._image_table, self._image_hint, of_image, lambda pane: (pane.image_stats_table, pane.noise_box.table)),
        ):
            shown = [not own(pane)[0].isHidden() for pane in page.panes]
            for column, (pane, there) in enumerate(zip(page.panes, shown), start=1):
                for row, key in enumerate(keys):
                    text = next(rows.text(key) for rows in own(pane) if key in rows) if there else "—"
                    table.item(row, column).setText(text)
            table.setVisible(any(shown))
            hint.setVisible(not any(shown))

    def refresh(self):
        """The rows follow the page's panes: letter, name, what it shows."""
        if self._page.layout_size == 1:
            return
        while self._rows.count():
            widget = self._rows.takeAt(0).widget()
            if widget is not None:
                discard(widget)
        page = self._page
        self.panes_meta.setText(f"{len(page.panes)} of {page.layout_size}")
        for pane in page.panes:
            letter = page.letter(pane)
            row = QFrame()
            row.setObjectName("Surface")
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(9, 5, 9, 5)
            row_layout.setSpacing(8)
            badge = QLabel(letter)
            badge.setObjectName("PaneBadge")
            badge.setProperty("letter", letter)
            row_layout.addWidget(badge)
            name = _Name()
            name.setFullText(pane_name(pane) or "No image")
            row_layout.addWidget(name)
            caption = _Caption()
            caption.setFullText(pane_caption(pane), _caption_tip(pane))
            row_layout.addWidget(caption)
            row_layout.addStretch()
            if pane is page.active_pane:
                editing = QLabel("editing")
                editing.setObjectName("Meta")
                row_layout.addWidget(editing)
            self._rows.addWidget(row)
        self.refresh_overlays()
        self.refresh_stats()

    def refresh_overlays(self):
        """The overlay switches are on while every pane has the overlay."""
        panes = self._page.panes
        for name, switch in self.overlay_switches.items():
            on = bool(panes) and all(overlay_box(pane, name).isChecked() for pane in panes)
            if switch.isChecked() != on:
                # (the row's look follows; the panes are not told)
                self._following = True
                try:
                    switch.setChecked(on)
                finally:
                    self._following = False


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
        self.header.customContextMenuRequested.connect(self._open_name_menu)
        row = QHBoxLayout(self.header)
        row.setContentsMargins(8, 0, 4, 0)
        row.setSpacing(8)
        self.badge = QLabel("A")
        self.badge.setObjectName("PaneBadge")
        row.addWidget(self.badge)
        self.caption = _Words()
        row.addWidget(self.caption)
        self.name = _Name("Meta")
        row.addWidget(self.name)
        row.addStretch()
        # Why a linked pane does not follow the image being edited
        self.notice = QLabel()
        self.notice.setObjectName("Badge")
        set_tone(self.notice, "warning")
        self.notice.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.notice.hide()
        row.addWidget(self.notice)
        self.link_button = QToolButton()
        self.link_button.setObjectName("RowButton")
        self.link_button.setFixedSize(CONTROL_SMALL, CONTROL_SMALL)
        self.link_button.setCheckable(True)
        self.link_button.setChecked(True)
        self.link_button.setAccessibleName("Follow the other panes")
        self.link_button.setAutoRaise(True)
        self.link_button.toggled.connect(lambda on: self._page.set_linked(self.pane, on))
        row.addWidget(self.link_button)
        self.close_button = QToolButton()
        self.close_button.setObjectName("RowButton")
        self.close_button.setFixedSize(CONTROL_SMALL, CONTROL_SMALL)
        self.close_button.setToolTip("Close this pane")
        self.close_button.setAccessibleName("Close pane")
        set_icon(self.close_button, "x")
        self.close_button.setAutoRaise(True)
        self.close_button.clicked.connect(lambda: self._page.remove_pane(self.pane))
        row.addWidget(self.close_button)
        self._layout.addWidget(self.header)
        self._layout.addWidget(pane, 1)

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

    def _open_name_menu(self, at):
        """What one wants with the image of this pane, or with its place."""
        self._page.player.stop()  # (it is of the image on screen)
        menu = self.pane.name_menu(self.header)
        menu.addSeparator()
        follows = menu.entry("Follow the other panes", self.link_button.click)
        follows.setCheckable(True)
        follows.setChecked(self.link_button.isChecked())
        menu.entry("All images again" if self._page.enlarged() else "This image alone", lambda: self._page.enlarge(self.pane))
        menu.entry("Close this pane", self.close_button.click).setEnabled(self.close_button.isEnabled())
        menu.popup(self.header.mapToGlobal(at))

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

    def set_active(self, active):
        self.setProperty("active", "true" if active else "false")
        _repolish(self)

    def set_closable(self, closable):
        self.close_button.setEnabled(closable)
        self.close_button.setToolTip(
            "Close this pane" if closable else "The only pane stays; close the tab instead"
        )

    def refresh(self):
        """The header follows the pane's image."""
        name, words = pane_name(self.pane), pane_words(self.pane)
        self.caption.setFullText(words or name or "No image", _caption_tip(self.pane))
        self.name.setFullText(name if words else "")

    def refresh_link(self):
        """The link toggle: on, off, or dimmed with the reason it cannot
        follow the active pane (another sky frame, or no sky in common),
        the reason also in a badge beside it."""
        pane = self.pane
        page = self._page
        on = pane.linked
        self.link_button.blockSignals(True)
        self.link_button.setChecked(on)
        self.link_button.blockSignals(False)
        set_icon(self.link_button, "link-2" if on else "link-2-off")
        reason, badge = unfollowed(pane, page)
        opacity = 0.45 if reason else 1.0
        if getattr(self, "_link_opacity", None) != opacity:
            self._link_opacity = opacity
            effect = QGraphicsOpacityEffect(self.link_button)
            effect.setOpacity(opacity)
            self.link_button.setGraphicsEffect(effect)
        self.notice.setText(badge or "")
        self.notice.setToolTip(reason or "")
        self.notice.setVisible(bool(badge))
        self.name.setVisible(not badge)  # (that takes its room)
        if reason:
            self.link_button.setToolTip(reason)
        elif on:
            self.link_button.setToolTip(
                "Follows the other panes (click to let it go its own way)" + stays_behind(pane, page)
            )
        else:
            self.link_button.setToolTip("Goes its own way (click to follow the other panes)")


def unfollowed(pane, page):
    """(why, badge) when linked ``pane`` cannot follow the active pane:
    its image is in another sky frame, or shares no sky with the active
    one; (None, None) otherwise."""
    active = page.active_pane
    if (
        not pane.linked
        or active is None
        or pane is active
        or pane.current_image_data is None
        or active.current_image_data is None
    ):
        return None, None
    letter = page.letter(active)
    kind, active_kind = frame_kind(pane), frame_kind(active)
    if kind != active_kind:
        own = FRAME_NAMES.get(kind, "no sky frame")
        theirs = FRAME_NAMES.get(active_kind, "no sky frame")
        return (
            f"Linked, but its own view: a {own} image cannot follow the "
            f"{theirs} image in pane {letter}",
            "Other frame",
        )
    distance = apart(pane, active)
    if distance is not None:
        return (
            f"Linked, but its own view: this image and pane {letter}'s share no "
            f"sky ({format_angle(distance)} apart, centre to centre), so zoom, pan, "
            "the crosshair and regions do not reach it. Open an image of the "
            "same part of the sky to compare them.",
            "No overlap",
        )
    return None, None


def stays_behind(pane, page):
    """What to say of a linked ``pane`` that has nothing to step to, or does
    not play along, or keeps its own range while the active pane's is shared,
    for it is of something else; else ""."""
    said = ""
    if pane.current_image_data is None:
        return said
    if page.sync.on["frames"] and not has_steps(pane):
        said += "\nIt does not step along: its file list has no other image"
    elif page.sync.on["frames"] and pane._is_remote_mode and not pane.timeline.along_planes:
        said += "\nIt steps along, but does not play along: its images are on a server"
    shared = page.sync.in_range()
    if shared and pane not in shared:
        here = "a composite" if pane.painted_composite() is not None else " · ".join(filter(None, pane.range_key()))
        there = " · ".join(filter(None, page.active_pane.range_key()))
        said += f"\nIts intensity range is its own: {here} here, {there} in pane {page.letter(page.active_pane)}"
    return said


class EmptySlot(QFrame):
    """A slot of the grid without an image: offers to add one (``addRequested``)."""

    addRequested = pyqtSignal(int)  # the slot's index

    def __init__(self, letter, index=0, parent=None):
        super().__init__(parent)
        self.setObjectName("EmptySlot")
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)
        layout.addStretch()
        self.letter = letter
        self.index = index
        badge = QLabel(letter)
        badge.setObjectName("PaneBadge")
        badge.setProperty("letter", letter)
        layout.addWidget(badge, 0, Qt.AlignHCenter)
        self.add_button = QPushButton("Add image…")
        self.add_button.setToolTip("Open a FITS file or CASA image in this pane")
        self.add_button.clicked.connect(lambda: self.addRequested.emit(self.index))
        layout.addWidget(self.add_button, 0, Qt.AlignHCenter)
        hint = QLabel("or drop a file here")
        hint.setObjectName("Hint")
        layout.addWidget(hint, 0, Qt.AlignHCenter)
        layout.addStretch()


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
        self.undo_offered = None  # (the notice with Undo, what it says of the last change)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self._framed = None  # (whether there is something to stand round, whether that is hidden: a full screen)
        self._layout_actions = self._layout_choices()
        self.header = PageHeader(self)
        layout.addWidget(self.header)

        splitter = self._splitter = QSplitter(Qt.Horizontal)
        splitter.setHandleWidth(1)
        splitter.setChildrenCollapsible(False)

        # The tools of the active pane, then the panes with its strip under them
        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        self._rails = QStackedWidget()
        self._rails.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Expanding)
        body.addWidget(self._rails)
        column = QWidget()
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

        self.sync_popover = SyncPopover(self, self)  # (it goes with the page)
        self._sync_button = sync_button(self)
        self._sync_button.setAccessibleName("How the panes follow each other")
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
        does not come and go with the active one), and View > Timeline is on."""
        return timeline_shown() and any(pane.timeline.wanted for pane in self.panes)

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
        inspector = QFrame()
        inspector.setObjectName("Inspector")
        layout = QVBoxLayout(inspector)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self._editing_row = self._build_editing_row()
        layout.addWidget(self._editing_row)

        self.inspector_tabs = QTabWidget()
        self.inspector_tabs.setObjectName("InspectorTabs")
        self.inspector_tabs.tabBar().setFocusPolicy(Qt.TabFocus)
        self._page_stacks = {name: QStackedWidget() for name, _attribute in PAGES}
        for name, stack in self._page_stacks.items():
            self.inspector_tabs.addTab(stack, name)
        self._compare_panel = ComparePanel(self)
        self.inspector_tabs.addTab(ScrollPage(self._compare_panel, fades=True), PANES)
        for name in ("Time", "Layers", PANES):
            self.offer_page(name, False)  # (until there are several images, a composite, several panes)
        self.show_page(saved(INSPECTOR_PAGE, "Display"))
        self.inspector_tabs.tabBarClicked.connect(self._keep_page)
        layout.addWidget(self.inspector_tabs, 1)
        self.cursor_values = PaneValues(self)
        return inspector

    def _keep_page(self, index):
        """The page the user went to is the one a new tab begins with."""
        if index >= 0:
            QSettings("SolarViewer", "SolarViewer").setValue(INSPECTOR_PAGE, self.inspector_tabs.tabText(index))

    def _page_index(self, name):
        """The tab of the inspector's page ``name``, or None."""
        tabs = self.inspector_tabs
        return next((index for index in range(tabs.count()) if tabs.tabText(index) == name), None)

    def offer_page(self, name, offered):
        """The inspector has its page ``name`` among the tabs, or not. The one
        shown gives way to the first when it goes."""
        index = self._page_index(name)
        if not offered and self.inspector_tabs.currentIndex() == index:
            self.inspector_tabs.setCurrentIndex(0)
        self.inspector_tabs.setTabVisible(index, offered)

    def show_page(self, name):
        """The inspector shows its page ``name`` ("Measure"), if it has it."""
        index = self._page_index(name)
        if index is not None and self.inspector_tabs.isTabVisible(index):
            self.inspector_tabs.setCurrentIndex(index)
            if self.frame_shown() and not self.inspector_unfolded():
                self.unfold_inspector(True)

    def refresh_pages(self):
        """The inspector has the pages the active pane needs: Time with images
        to go through, Layers with a composite."""
        pane = self._active
        if pane is not None:
            self.offer_page("Time", pane.timeline.wanted)
            self.offer_page("Layers", pane.composite is not None)

    def _layout_choices(self):
        """The commands that give the page so many slots as LAYOUTS has them."""
        group, actions = QActionGroup(self), {}
        group.setExclusive(True)
        for size, name, tip in LAYOUTS:
            action = actions[size] = QAction(icon(name), tip, self)
            action.setCheckable(True)
            action.setToolTip(tip)
            action.triggered.connect(lambda _checked, size=size: self.set_layout(size))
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
        layout.setContentsMargins(14, 0, 10, 0)
        layout.setSpacing(8)
        self._editing_badge = QLabel("A")
        self._editing_badge.setObjectName("PaneBadge")
        layout.addWidget(self._editing_badge)
        editing = QLabel("Editing")
        editing.setObjectName("Label")
        layout.addWidget(editing)
        self._editing_name = _Name()
        layout.addWidget(self._editing_name)
        layout.addStretch()
        layout.addWidget(self._sync_button)
        self._editing_apply = link_button("Apply to all panes", self.apply_display_to_all)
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
        self._editing_name.setFullText(name or "No image")
        self._editing_apply.setEnabled(bool(name))
        self._editing_apply.setToolTip(
            "Give every pane this pane's colormap, stretch, gamma and overlays, "
            "and its range where the Stokes product and unit match.\n" + (OWN_COLOURS if name else "Open an image first")
        )

    # ----------------------------------------------------------- panes
    def _chrome(self, pane):
        """(stack, the pane's widget for it) for each piece of chrome."""
        return (
            (self.header.panes, pane.top_bar),
            (self._rails, pane.rail),
            (self._timelines, pane.timeline.strip),
            *((self._page_stacks[name], getattr(pane, attribute)) for name, attribute in PAGES),
        )

    def add_pane(self, pane, slot=None):
        """Take ``pane`` (a SolarRadioImageTab built for this page) into
        ``slot``, or the first free one (the layout grows when none is);
        the first pane added is the active one."""
        if len(self.panes) >= MAX_PANES:
            raise ValueError(f"a page holds at most {MAX_PANES} panes")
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
        set_hand_cursor(self.frames[pane])
        if slot is None:
            self._resize_slots(self._fitting_layout(len(self.panes) + 1))
            slot = self.free_slot()
            self.slots[slot] = pane
            self.set_layout(len(self.slots))
        else:
            self.slots[slot], self._enlarged = pane, None
            self._place_panes()
        # The overlays every pane draws, the new one draws too, and alike
        for name in self._compare_panel.overlay_switches:
            box = overlay_box(pane, name)
            others = [p for p in self.panes if p is not pane]
            if others and all(overlay_box(p, name).isChecked() for p in others):
                overlay_style(pane, name).update(overlay_style(self._active, name))
                box.setChecked(True)
            box.toggled.connect(lambda _on: self._compare_panel.refresh_overlays())
        if self._active is None:
            self.set_active_pane(pane)
        else:
            self._active.share_tool()  # (the page's tool)
        return pane

    def new_pane(self, slot=None):
        """A pane of this page, in ``slot`` or the first free one (the
        layout grows if every slot is taken). None when the page is full."""
        if len(self.panes) >= MAX_PANES:
            return None
        from ..viewer import SolarRadioImageTab

        pane = SolarRadioImageTab(self, "")
        self.add_pane(pane, slot)
        pane.downsample_toggle.setChecked(self.window().fast_preview)
        return pane

    def remove_pane(self, pane):
        """Close ``pane``; its slot is left empty, the other panes where
        they are. The only pane stays."""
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
            stack.removeWidget(widget)
            theme_manager.forget_with(widget)  # (each may be the last to go)
            discard(widget)
        if self._active is pane:
            self._active = None
            # The nearest pane after it takes over, else the nearest before
            after = [p for p in self.slots[index:] if p is not None]
            before = [p for p in self.slots[:index] if p is not None]
            self.set_active_pane(after[0] if after else before[-1])
        pane.cleanup()
        self._grid.removeWidget(frame)
        theme_manager.forget_with(frame)
        discard(frame)
        if has_keys and self._active.canvas_shown():  # (or what comes next in the window would have them)
            self._active.canvas.setFocus()
        self._place_panes()
        self.refresh_timelines()
        share_anew(self)

    def series_changed(self):
        """The images a pane goes through are others: its timeline may come
        or go, and the window's commands on them."""
        self.refresh_timelines()
        self.header.refresh()  # (it says which of them is shown)
        window = self.window()
        if hasattr(window, "refresh_commands"):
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
        load goes again."""
        pane = self.new_pane(slot)
        if pane is None:
            return False
        self.set_active_pane(pane)
        pane.goes_again = True
        pane.await_image(path, at_once=True)
        loaded = self._open_at(pane, path, position)
        if not loaded or pane.current_image_data is None:
            self.remove_pane(pane)
        return loaded

    def _open_at(self, pane, path, position):
        """``pane`` opens ``path``; while it loads, it says which of several
        that is, if ``position`` (n, of) is given."""
        pane.batch_position, pane.batch_refused = position, self._refused
        try:
            return pane.open_path(path)
        finally:
            pane.batch_position = pane.batch_refused = None

    def add_image(self, slot=None):
        """Choose an image for ``slot`` (the first free one otherwise): on
        the server when connected to one."""
        from ..ui.open_image import choose_image
        from ..ui.recent_files import last_image_folder

        window = self.window()
        connection = getattr(window, "remote_connection", None)
        if connection is not None and connection.is_connected():
            self._add_remote_image(window, slot)
            return

        shown = [pane for pane in self.panes if pane.imagename]
        start = shown[-1].source_folder() if shown else last_image_folder()
        path = choose_image(self.window(), "Open an image to compare", directory=start)
        if path:
            self.open_in_new_pane(path, slot)

    def _add_remote_image(self, window, slot):
        """An image from the server's remote file browser into ``slot``."""
        from .file_navigation import FileNavigationMixin

        def on_image(local_path, is_remote, folder):
            pane = self.new_pane(slot)
            if pane is None:
                return
            self.set_active_pane(pane)
            pane.goes_again = True
            pane.await_image(local_path, at_once=True)
            loaded = pane.show_remote_image(window, local_path, is_remote, folder)
            if not loaded or pane.current_image_data is None:
                self.remove_pane(pane)

        FileNavigationMixin.browse_remote(window, on_image)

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
        self._compare_panel.refresh()
        self.refresh_sync()
        self.header.refresh()
        self.update_title()
        self.player.pane_chosen(pane)
        if self._enlarged not in (None, pane):
            self.enlarge(pane)

    def pane_changed(self, pane):
        """``pane``'s image changed: its header and the title follow."""
        frame = self.frames.get(pane)
        if frame is not None:
            frame.refresh()
        self._compare_panel.refresh()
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
        if key == "range":  # (the switch on the page Display, of the panes linked)
            linked = [pane for pane in self.panes if pane.linked]
            (self._active if self._active in linked else linked[0]).set_same_range(on)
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
        """The Synced button, the popover, the headers' link toggles and
        the status bar say which panes are in sync."""
        shared = [(what, " ".join(map(self.letter, panes))) for what, panes in self.sync.shared()]
        self._sync_button.setText(shared[0][1] if shared else "")
        set_icon(self._sync_button, "link-2" if shared else "link-2-off")
        said = [f"Panes {letters} follow each other on {what}" for what, letters in shared]
        self._sync_button.setToolTip(
            "\n".join([*(said or ["The panes go their own way"]), "Click for how the panes follow each other"])
        )
        for frame in self.frames.values():
            frame.refresh_link()
        if self.sync_popover.isVisible():
            self.sync_popover.refresh()
        self.cursor_values.clear()
        # (a page behind the one shown is drawn, too, and has no say then)
        if self.layout_size > 1 and self.isVisibleTo(self.window()):
            count = len([pane for pane in self.panes if pane.current_image_data is not None])
            said = f"{count} image{'s' if count != 1 else ''}"
            said += "".join(f" · {what} synced on {letters}" for what, letters in shared)
            stray = self.unfollowed_note()
            if stray:
                said += f" · {stray}"
            status = self.window().statusBar()
            # (each drawing of a pane comes here, too: what a new one says of
            # its view stays until it, or the panes in sync, change)
            if said != self._sync_said or status.currentMessage() != (self.sync.note or None):
                status.showMessage(said)
            self._sync_said = said

    def unfollowed_note(self):
        """Which linked panes cannot follow the active one, for the status
        bar; "" when every one can."""
        stray = [pane for pane in self.panes if unfollowed(pane, self)[1]]
        if not stray or self._active is None:
            return ""
        return (
            f"{' '.join(self.letter(pane) for pane in stray)} cannot follow "
            f"{self.letter(self._active)}: see the pane header"
        )

    def regions_changed(self):
        """A region drawn (or mirrored): the Compare tab's tables follow,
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
        with more than one slot, with the axes and the colorbar the page's
        switches ask for. Returns the panes that will draw again."""
        compact = self.layout_size > 1
        wanted = (compact, compact and self.full_axes, compact and self.colorbar)
        redrawing = []
        for pane in self.panes:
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
        task = begin_activity("Drawing the panes…", self, blocking=False)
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
            name: (overlay_box(source, name).isChecked(), overlay_style(source, name))
            for name in SHARED_OVERLAYS
        }
        others = [pane for pane in self.panes if pane is not source]
        apart = [pane for pane in others if pane.current_image_data is not None and pane._look_kind != source._look_kind]
        with busy("Applying the display to the panes…", self) as task:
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
            said = f"Pane {letter}'s overlays applied to every pane: its colours are those of a composite"
        elif apart:
            keep = "keeps its colours" if len(apart) == 1 else "keep their colours"
            said = f"Pane {letter}'s display applied to every pane; {kept} {keep}: a difference has its own"
        else:
            said = f"Pane {letter}'s display applied to every pane"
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
            *(overlay_box(pane, name) for name in overlays),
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
                overlay_box(pane, name).setChecked(on)
                overlay_style(pane, name).update(style)
        finally:
            for control in controls:
                control.blockSignals(False)
        pane.update_gamma_slider_state()
        for row in pane._overlay_rows:
            row.refresh()
        if pane.current_image_data is not None:
            pane.update_display()

    # ---------------------------------------------------------- layout
    def combined(self):
        """How more than one image is looked at here, in a word or two; "" while
        an image is shown alone."""
        pane = self._active
        if self.layout_size > 1:
            return "Side by side"
        if pane.shown_composite() is not None:
            return "Composite"
        return "Difference" if pane.compared_on_screen() is not None else ""

    def show_alone(self):
        """The image of the active pane alone: the other panes go, a composite
        waits for the key C, a difference is the image itself again."""
        pane = self._active
        if self.layout_size > 1:
            for other in self.panes:
                if other is not pane:
                    self.remove_pane(other)
            self.set_layout(1)
        elif pane.shown_composite() is not None:
            pane.show_composite(False)
        elif pane.compared is not None:
            pane.show_difference("")

    def enlarge(self, pane):
        """``pane`` has the room of all, the others wait unseen; or all are in
        sight again."""
        self._enlarged = None if self._enlarged is pane else pane
        self.set_active_pane(pane)
        self._place_panes()

    def enlarged(self):
        """Whether one pane has the room of all."""
        return self._enlarged is not None

    @staticmethod
    def _fitting_layout(count):
        """The smallest layout with room for ``count`` panes."""
        for size, _icon, _tip in LAYOUTS:
            if size >= count:
                return size
        return MAX_PANES

    def set_layout(self, size):
        """Show ``size`` slots (one of LAYOUTS); not fewer than there are panes."""
        if size not in self._layout_actions or size < len(self.panes):
            self._layout_actions[self.layout_size].setChecked(True)
            return
        self.layout_size, self._enlarged = size, None
        self._layout_actions[size].setChecked(True)
        self._resize_slots(size)
        self.header.refresh()  # (at once: the panes themselves are placed once the page has dimmed)
        self._place_panes()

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

    def _veil(self):
        """The picture of the image area that covers the change of layout
        about to happen, if the page is on screen to see it; None
        otherwise."""
        veil = self._veil_widget
        if veil is not None and (_qt_deleted(veil) or veil.fading()):
            veil = self._veil_widget = None
        if veil is None and self.isVisible() and not self.rect().isEmpty():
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

    def _place_panes(self, now=False):
        """Lay the panes out in the grid, a slot offering an image where
        there is none; alone, a pane fills the grid without a header. On
        screen, the change happens under a picture of the image area as
        it was: once that has dipped to the background the panes move,
        and the new layout fades in once they have drawn."""
        veil = self._veil()
        if veil is not None and not now:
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
                frame.set_closable(len(self.panes) > 1)
                self._grid.addWidget(frame, row, column)
                frame.show()  # (only what is shown takes its room in the grid)
            else:
                slot = EmptySlot(LETTERS[index], index)
                slot.addRequested.connect(self.add_image)
                set_hand_cursor(slot)
                self._grid.addWidget(slot, row, column)
                slot.show()
                self._slots.append(slot)
        rows = 1 + max(row for row, _column in positions)
        columns = 1 + max(column for _row, column in positions)
        for row in range(2):
            self._grid.setRowStretch(row, 1 if row < rows else 0)
        for column in range(3):
            self._grid.setColumnStretch(column, 1 if column < columns else 0)
        self.setAcceptDrops(not single)
        self.offer_page(PANES, not single)
        self._editing_row.setVisible(not single)
        self.cursor_values.clear()
        self.show_frame()
        self.header.refresh()
        self._show_editing()
        self._compare_panel.refresh()
        self.refresh_sync()
        for size, action in self._layout_actions.items():
            action.setEnabled(size >= len(self.panes))
            action.setToolTip(
                dict((s, t) for s, _i, t in LAYOUTS)[size]
                if size >= len(self.panes)
                else "Close a pane first"
            )
        self.update_title()
        if veil is not None:
            self._grid.activate()  # (the canvases have their new sizes)
            veil.wait_for(  # (a pane that keeps its size has nothing to draw)
                pane for pane in self.panes
                if pane.imagename and pane.canvas.isVisible() and (_plot_due(pane) or pane.canvas.size() != sizes.get(pane))
            )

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
        if is_busy():
            QTimer.singleShot(100, lambda: self._open_when_free(paths, target, window))
        elif _qt_deleted(self) or self.closed:
            window.open_paths(paths)
        else:
            images = [path for path in paths if not is_region_file(path)]
            if images:
                self._open_dropped(images, target)
            elif isinstance(target, PaneFrame) and not _qt_deleted(target):
                self.set_active_pane(target.pane)
            self._opening_drop = False
            for path in filter(is_region_file, paths):  # (on the image dropped last, or on)
                window.import_regions(path, self._active)

    def _open_dropped(self, paths, target):
        """Open ``paths``, the first where they were dropped (``target``), in
        turn, saying how far along; Cancel on one leaves the rest unopened.
        What did not open is said at the end, in one window."""
        if target is not None and _qt_deleted(target):
            target = None
        into_pane = isinstance(target, PaneFrame)
        total = 0
        status = self.window().statusBar()
        name = os.path.basename(paths[0].rstrip("/"))
        task = begin_activity(f"Opening {name}…", self, blocking=False)
        opened = 0
        outcome = ""
        refused = self._refused = [] if len(paths) > 1 else None
        try:
            for index, path in enumerate(paths):
                # Asked for each file: one that did not load left its pane free
                room = MAX_PANES - len(self.panes) + (into_pane and index == 0)
                if room <= 0:
                    outcome = f"Opened {opened} of {len(paths)} files: a tab holds {MAX_PANES} images at most"
                    break
                total = min(len(paths), index + room)
                position = None
                if total > 1:
                    position = (index + 1, total)
                    name = os.path.basename(path.rstrip("/"))
                    task.update(label=f"Opening {name}…", done=index, total=total)
                    status.showMessage(f"Opening {index + 1} of {total}: {name}…")
                if index == 0 and into_pane:
                    self.set_active_pane(target.pane)
                    loaded = self._open_at(target.pane, path, position)
                else:
                    slot = target.index if index == 0 and isinstance(target, EmptySlot) else None
                    loaded = self.open_in_new_pane(path, slot, position)
                if loaded is None:  # cancelled
                    outcome = f"Cancelled: opened {opened} of {len(paths)} files"
                    break
                opened += bool(loaded)
                if total > 1:
                    task.update(done=index + 1)
        finally:
            task.finish()
            self._opening_drop, self._refused = False, None
        if refused:
            self.window().say_unopened(refused, len(paths))
        if not outcome and len(paths) > 1:
            outcome = f"Opened {opened} of {len(paths)} files"
        if outcome:
            status.showMessage(outcome)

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

    def pane_passes(self, pane):
        """Another image is on the screen of ``pane``, before its own: its
        header and the tab name that one."""
        if self.layout_size > 1:
            self.frames[pane].refresh()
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
        clock = clock_text(first.image_on_screen()[2]) or self._pane_names.get(first) or pane_name(first)
        return " · ".join(filter(None, (f"{len(self.panes)} images", clock)))

    def update_title(self):
        window = self.window()
        if hasattr(window, "set_tab_title"):
            window.set_tab_title(self, self.title(), self.tab_caption())

    def tab_caption(self):
        """The time and frequency of a tab's one image ("13:25:00 ·
        110.74 MHz"), which stand for a long file name. There is no room for
        more than the two times of a difference."""
        if len(self.panes) != 1 or self.panes[0].shown_composite() is not None:
            return ""
        compared = self.panes[0].compared_on_screen()
        times = in_words(compared).clocks if compared is not None else ""
        return times or pane_words(self.panes[0])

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
