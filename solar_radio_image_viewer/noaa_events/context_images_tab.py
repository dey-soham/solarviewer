"""
The page Images of the Solar activity window: images of the Sun from several
instruments, in groups that each ask for their images only when they are on,
downloaded a few at a time.
"""

import logging
import os
import re
from datetime import date, datetime, time, timedelta
from functools import partial
from time import monotonic, time as now

import numpy as np
from PyQt5.QtWidgets import (
    QBoxLayout,
    QCheckBox,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QFrame,
    QMenu,
    QScrollArea,
)
from PyQt5 import sip
from PyQt5.QtCore import QEvent, QSettings, Qt, QTimer, QUrl, pyqtSignal
from PyQt5.QtGui import QDesktopServices, QImage, QPainter, QPixmap
from .. import helioviewer_api as hv
from ..helioviewer_catalog import KNOWN_BY_ID
from ..helioviewer_use import into_viewer, main_window, put_under, why_not_under
from ..solar_context import context_images as ci
from ..solar_context import radio_images as ri
from ..solar_context.archives import still_growing, utc_today
from ..ui.activity import ActivityLabel, begin_activity
from ..ui.busy import busy, when_free
from ..ui.download_parts import abandon, abandoned
from ..ui.messages import SAVING, fault, not_opened, not_saved, toast
from ..ui.saving import ask_save_path
from ..ui.styles import CONTROL_HEIGHT, SPACE_L, SPACE_M, SPACE_S, SPACE_XS, set_tone
from ..ui.widgets import chips, empty_note, link_button, quiet_button
from ..utils.reasons import because, why_failed
from ..utils.saved_settings import saved
from ..utils.sizes import progress_text
from ..utils.words import counted
from .cache import _noaa_cache, keep
from .day_events import clock_hours
from .large_view import FullImageViewer
from .pages import IMAGES, SharedLine
from .widgets import (
    NOT_LOADED,
    ClickableLabel,
    ElidedLabel,
    Tiles,
    image_problem,
    source_note,
)
from .workers import (
    ArchiveFile, ImageSaver, MovieStillLoader, StoppableThread, Stopped, ThumbnailLoader, is_due, saved_early, thumbnail_image,
)
logger = logging.getLogger(__name__)

MAX_CONCURRENT = 4
MOST_LEFT_BEHIND = 2 * MAX_CONCURRENT  # stalled downloads a change of tiles has left: no more start until they end
WAIT_FOR_THREADS_MS = 1000
LEAST_TILE = 140  # of an image to make out what it shows
ROOM_TO_SAY = 340  # for how many images there are, of when, and the link to others, in pixels
CLICK_TILE = "Click to see all of the image, large"
UNDER_TIP = "This picture under the radio image of the main window, in one figure with it"
RECENT_DAYS = 30  # archives can still add to a date this recent, so it is asked again each day
GROUP_HINTS = {"viewpoints": "Not the Sun as seen from Earth: each caption says where it was seen from"}
FAR_MINUTES = 60  # an image further than this from the time asked for is flagged
WIDEST_TIME = "00:00 +76m"
IMAGE_CREDITS = {
    "Helioviewer": 'Data source: <a href="https://helioviewer.org/">Helioviewer.org</a> '
    "and the missions named on the tiles",
    "SolarMonitor": 'Data source: <a href="https://solarmonitor.org/">SolarMonitor.org</a>',
    "SunDish": f'<a href="{ri.SUNDISH_PAGE}">SunDish</a> (INAF)',
    "EOVSA": f'<a href="{ri.EOVSA_PAGE}">EOVSA</a> (NJIT)',
    "SRH": f'<a href="{ri.SRH_PAGE}">SRH</a> (ISTP)',
    "OVRO-LWA": f'<a href="{ri.LWA_PAGE}">OVRO-LWA</a>',
}


def is_lwa_movie(image):
    """OVRO-LWA's daily movie, which Images of the Sun plays."""
    return bool(image.link) and image.key == "OVRO-LWA movie" and image.proved_day is not None


def span_text(minutes):
    """A length of time in words: ``76 min``, ``3 h 10 min``."""
    minutes = abs(minutes)
    return f"{minutes} min" if minutes < 120 else f"{minutes // 60} h {minutes % 60} min"


def short_span(minutes):
    """A signed length of time for a tile's one line: ``+76m``, ``−3h10``. Any
    longer takes the end off a title, which tells LASCO C2 from C3."""
    sign = "+" if minutes > 0 else "−"
    minutes = abs(minutes)
    return f"{sign}{minutes}m" if minutes < 120 else f"{sign}{minutes // 60}h{minutes % 60:02d}"


def minutes_off(image, near):
    """How far ``image`` is from ``near`` (a datetime or None), 0 if it has no time."""
    moment = ci.image_moment(image)
    if not (moment and near):
        return 0
    end = getattr(image, "image_end", None)
    if isinstance(end, datetime) and moment <= near <= end:
        return 0  # a map made across that time
    return round((moment - near).total_seconds() / 60)


def is_recent(day):
    """Whether the archives of radio images can still add to ``day``."""
    return utc_today() - day <= timedelta(days=RECENT_DAYS)


def are_dated(images):
    """Whether any of a list of ``images``, or None, is known to be of a day:
    one that Helioviewer did not answer for is in the list all the same."""
    return any(ci.image_day(image) is not None for image in images or ())


def about(image):
    """Whose ``image`` it is, and what it shows."""
    return [f"Instrument: {image.instrument}", image.description, f"Credits: {image.credits}"]


def image_details(image, near=None):
    """What a tile leaves out, a line each."""
    moment = ci.image_moment(image)
    lines = [*about(image), f"{moment:%Y-%m-%d %H:%M:%S} UTC" if moment else f"{ci.image_day(image)}"]
    minutes = minutes_off(image, near)
    if minutes:
        lines.append(f"{span_text(minutes)} {'after' if minutes > 0 else 'before'} {near:%H:%M}")
    return lines


def caption_time(image, near=None, noon=False):
    """A tile's time, and whether it is too far from ``near`` (a datetime) to
    pass for it, or in doubt. SolarMonitor's images are dated by their folder
    alone. ``noon``: ``near`` is the list's own time, not one that was asked for."""
    moment = ci.image_moment(image)
    doubted = bool(image.doubt)
    if moment is None:
        return image.span or str(ci.image_day(image)), doubted
    minutes = minutes_off(image, near)
    far = abs(minutes) > FAR_MINUTES
    if image.span:
        return image.span, far or doubted
    if not minutes or (noon and not far):  # at noon a time is only said to be off when it is
        return f"{moment:%H:%M}", doubted
    return f"{moment:%H:%M} {short_span(minutes)}", far or doubted


def left_out_text(left_out, not_yet=()):
    """The line naming the images that are not shown, by the date they have,
    and the instruments not yet at work on the date."""
    by_date = {}
    for image in left_out:
        by_date.setdefault(_nearest(image), []).append(image.title)
    for title, first in not_yet:
        by_date.setdefault(f"from {first}", []).append(title)
    return "Not shown: " + " · ".join(f"{', '.join(titles)} ({date})" for date, titles in by_date.items())


def _nearest(image):
    day = ci.image_day(image)
    return f"nearest {day}" if day else "date not known"


def tile_title(image):
    """A tile's title, with where it was seen from if not from Earth: the
    side and angle tell that, and the heading and the tooltip say the rest."""
    if image.view:
        return f"{image.title} · {image.view.removesuffix(' of Earth')}"
    return f"{image.title} · not from Earth" if image.title in ci.OTHER_VIEW_TITLES else image.title


def thumbnail_key(image):
    """What ``image``'s thumbnail is cached under: with the time it was taken,
    as the list of a day under way moves on to later images. What does not
    change with the time has a key of its own."""
    moment = ci.image_moment(image)
    if image.key or moment is None:
        return image.key or image.title
    return f"{image.title} {moment:%H%M%S}"


def load_image_groups():
    on = saved("solar_activity/image_groups", ",".join(ci.USUAL_GROUPS)).split(",")
    return {key for key, _name in ci.GROUPS if key in on}


def save_image_groups(keys):
    QSettings("SolarViewer", "SolarViewer").setValue("solar_activity/image_groups", ",".join(sorted(keys)))


def all_eovsa_bands():
    return QSettings("SolarViewer", "SolarViewer").value("solar_activity/eovsa_all_bands", "0") == "1"


def save_all_eovsa_bands(on):
    QSettings("SolarViewer", "SolarViewer").setValue("solar_activity/eovsa_all_bands", "1" if on else "0")


def eovsa_artefacts(image):
    """Whether an EOVSA map's QImage looks like artefacts, not the Sun."""
    side = ri.EOVSA_SIDE
    image = image.scaled(side, side, Qt.IgnoreAspectRatio, Qt.SmoothTransformation).convertToFormat(QImage.Format_RGB32)
    pixels = image.constBits()
    pixels.setsize(image.byteCount())
    array = np.frombuffer(pixels, np.uint8).reshape(side, image.bytesPerLine() // 4, 4)
    return ri.fills_the_sky(array[:, :side, :3].mean(axis=2))


def squared(image):
    """``image`` centred on black, so that a square tile never stretches it."""
    if image.width() == image.height():
        return image
    side = max(image.width(), image.height())
    square = QImage(side, side, QImage.Format_RGB32)
    square.fill(Qt.black)
    painter = QPainter(square)
    painter.drawImage((side - image.width()) // 2, (side - image.height()) // 2, image)
    painter.end()
    return square


class ImagesNearTime(StoppableThread):
    """Looks up the day's images nearest to a time of day (a dozen requests)."""

    found = pyqtSignal(object)
    failed = pyqtSignal(str)
    looked_up = pyqtSignal(int, int)  # images so far, of this many

    def __init__(self, day, when):
        super().__init__()
        self.day = day
        self.when = when

    def run(self):
        try:
            images = ci.fetch_context_images(self.day, progress=self._looked_up, when=self.when)
            self.check_stop()
            self.found.emit(images)
        except Stopped:
            pass
        except Exception as e:
            self.failed.emit(why_failed(e))

    def _looked_up(self, done, total):
        self.check_stop()
        self.looked_up.emit(done, total)


class MoreImages(StoppableThread):
    """Looks up the layers of the groups that are on, a request or two each."""

    found = pyqtSignal(object, object, object)  # day, time (None for noon), images
    failed = pyqtSignal(str)

    def __init__(self, day, when, layers):
        super().__init__()
        self.day = day
        self.when = when
        self.layers = layers

    def run(self):
        try:
            images = ci.fetch_from_helioviewer(
                self.day, lambda _done, _total: self.check_stop(), self.when or ci.NOON, self.layers
            )
            self.check_stop()
            self.found.emit(self.day, self.when, images)
        except Stopped:
            pass
        except Exception as e:
            self.failed.emit(why_failed(e))


def sundish_index():
    """The index, asked for at most daily, and a sentence if it is not fresh.
    The last good copy stands in while the archive does not answer."""
    kept = _noaa_cache.load_sundish_index()
    if kept and datetime.now() - kept["fetched"] < timedelta(days=ri.INDEX_DAYS):
        return kept["rows"], ""
    try:
        rows, refused = ri.parse_sundish_index(ri.fetch_sundish_index())
    except ri.RadioProblem as e:
        if kept is None:
            raise
        return kept["rows"], f"SunDish index from {kept['fetched']:%Y-%m-%d}: {e}"
    if refused:
        logger.info("SunDish index: %d rows do not agree on their date", refused)
    keep(_noaa_cache.save_sundish_index, rows, refused)
    return rows, ""


class RadioImages(StoppableThread):
    """What the radio archives have for a date, or what stands in the cache:
    a request or two each, off the window's thread. ``found`` carries the date
    it is for, and the list is only saved under that date."""

    found = pyqtSignal(object, object, object)  # day, images, notes

    def __init__(self, day, only_cached=False, refresh=False):
        super().__init__()
        self.day = day
        self.only_cached = only_cached
        self.refresh = refresh  # a press of Fetch, which asks again for a date that can still grow
        self.saved = None  # what the cache has, for a source that cannot be asked

    def _settled(self, record):
        """Whether what was saved can stand: an old date with no source in
        trouble, or a recent one that was asked today."""
        if record is None or record["notes"].get("trouble") or (self.refresh and still_growing(self.day)):
            return False
        return not is_recent(self.day) or record.get("asked") == utc_today().isoformat()

    def run(self):
        try:
            record = _noaa_cache.load_radio_images(self.day)
            if self.only_cached or self._settled(record):
                if record is not None:
                    self.found.emit(self.day, record["images"], record["notes"])
                return
            self.saved = record
            images, notes = self.ask()
            self.check_stop()
            keep(_noaa_cache.save_radio_images, self.day, images, notes)
            self.found.emit(self.day, images, notes)
        except Stopped:
            pass
        except Exception as e:
            logger.warning("Radio images of %s failed: %s", self.day, e)
            self.found.emit(self.day, [], {"said": [because("The radio images could not be fetched", why_failed(e))], "trouble": True})

    def ask(self):
        images, said, notes = [], [], {}
        troubles = {}  # what went wrong, with the sources it went wrong with
        saved = self.saved or {"images": [], "notes": {}}

        def source(name, ask):
            """Each source on its own: one in trouble leaves the others, and
            what it gave before."""
            self.check_stop()
            try:
                return ask()
            except ri.RadioProblem as e:
                trouble = str(e)
            except Exception as e:
                logger.warning("%s failed: %s", name, e)
                trouble = "could not be read"
            troubles.setdefault(trouble, []).append(name)
            images.extend(image for image in saved["images"] if image.credits == name)
            return None

        index = source("SunDish", sundish_index)
        if index is not None:
            rows, stale = index
            maps, note = ri.sundish_for_date(rows, self.day)
            images += ri.check_sundish_files(maps)
            self.check_stop()
            if note:
                said.append(note)
                nearest = ri.nearest_sundish(rows, self.day)
                notes["nearest_sundish"] = nearest.isoformat() if nearest else ""
            if stale:
                said.append(stale)
                notes["trouble"] = True

        eovsa = source("EOVSA", lambda: ri.fetch_eovsa(self.day))
        if eovsa is not None:
            maps, note, thumbnail = eovsa
            images += maps
            if note:
                said.append(note)
            if thumbnail is not None:
                keep(_noaa_cache.save_thumbnail, self.day, f"EOVSA {ri.EOVSA_USUAL[0]}", thumbnail)

        stamps = source("SRH", lambda: ri.fetch_srh_stamps(self.day))
        if stamps is not None:
            notes["srh_stamps"] = stamps
            if not stamps:
                said.append("No SRH images for this date")
        elif saved["notes"].get("srh_stamps"):
            notes["srh_stamps"] = saved["notes"]["srh_stamps"]

        movie = source("OVRO-LWA", lambda: ri.fetch_lwa_movie(self.day))
        if movie is not None:
            images += movie[0]
            if movie[1]:
                said.append(movie[1])

        if troubles:
            notes["trouble"] = True
        # The troubles first, and with no connection one line for them all
        notes["said"] = [f"{', '.join(names)}: {trouble}" for trouble, names in troubles.items()] + said
        return images, notes


class ImageLabel(ClickableLabel):
    """A tile's image, stretched over the tile: ``squared`` keeps it true.
    ``check`` looks at the image once it is here, where a tile asks for that."""

    def __init__(self):
        super().__init__()
        self.check = None
        self.setAlignment(Qt.AlignCenter)
        self.setWordWrap(True)
        self.setScaledContents(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(CLICK_TILE)

    def setText(self, text):
        self.setMargin(SPACE_S)  # words keep off the edges that an image fills
        super().setText(text)

    def setPixmap(self, pixmap):
        self.setMargin(0)
        super().setPixmap(pixmap)


class ImageTile(QWidget):
    """An image and, under it, its title and time. They share a line where
    they fit, and the time goes under the title where not: the end of a title
    is what tells one image from another. The tooltip has it all."""

    def __init__(self, title, when, far, details, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACE_XS)

        well = QFrame(self)
        well.setObjectName("ImageWell")
        layout.addWidget(well, 1)
        well_layout = QVBoxLayout(well)
        well_layout.setContentsMargins(0, 0, 0, 0)
        self.label = ImageLabel()
        well_layout.addWidget(self.label)

        self.caption = QWidget(self)
        layout.addWidget(self.caption)
        self.caption.setToolTip(details)
        self.caption_layout = QBoxLayout(QBoxLayout.LeftToRight, self.caption)
        self.caption_layout.setContentsMargins(0, 0, 0, 0)
        self.caption_layout.setSpacing(SPACE_S)
        self.title = ElidedLabel(title)
        self.title.setToolTip(details)
        self.caption_layout.addWidget(self.title, 1)
        self.time = QLabel(when)
        self.time.setObjectName("SecondaryText")
        if far:
            set_tone(self.time, "warning")
        self.caption_layout.addWidget(self.time)

    def check_map(self, image):
        """An EOVSA map, once it has come, can turn out to be no map of the Sun."""
        if eovsa_artefacts(image):
            self.time.setText("artefacts?")
            set_tone(self.time, "warning")
            details = f"{ri.EOVSA_ARTEFACTS}\n{self.caption.toolTip()}"
            self.caption.setToolTip(details)
            self.title.setToolTip(details)
            self.label.setToolTip(ri.EOVSA_ARTEFACTS)

    def open(self):
        self.label.clicked.emit()

    def ask(self, place):
        """What else can be done with it, at ``place`` on the screen."""
        self.customContextMenuRequested.emit(self.mapFromGlobal(place))

    def one_line_width(self):
        """What the title needs beside a time, whichever time it is: the same
        images at another time keep their grid."""
        self.title.ensurePolished()
        self.time.ensurePolished()
        title = self.title.fontMetrics().horizontalAdvance(self.title.text())
        return title + SPACE_S + self.time.fontMetrics().horizontalAdvance(WIDEST_TIME)

    def two_lines(self, on):
        self.caption_layout.setDirection(QBoxLayout.TopToBottom if on else QBoxLayout.LeftToRight)
        self.caption_layout.setSpacing(0 if on else SPACE_S)
        self.caption_layout.setStretchFactor(self.title, 0 if on else 1)


class GroupHeading(QWidget):
    """A group's name over its tiles, with what it has to say on one line:
    the line gives way, and the tooltip has it all."""

    def __init__(self, name, said=(), links=()):
        super().__init__()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACE_S)
        self.name = QLabel(name)
        self.name.setObjectName("Heading")
        layout.addWidget(self.name)
        self.hint = ElidedLabel(" · ".join(said))
        self.hint.setObjectName("Hint")
        self.hint.setToolTip("\n".join(said))
        layout.addWidget(self.hint, 1)
        for button in links:
            layout.addSpacing(SPACE_S)
            layout.addWidget(button)


class TileGrid(Tiles):
    """As many columns of square tiles as fit the width, in ``area``, under
    the heading of each group."""

    def __init__(self, area):
        super().__init__()
        self.area = area
        self.tiles = []
        self.groups = []  # (heading or None, tiles)
        self.setAccessibleName("Images of the day")
        area.setFocusPolicy(Qt.NoFocus)  # (the keys are at a tile, and it scrolls to that)
        area.installEventFilter(self)  # the fit reads its size, which can change while this one's does not

    def shown(self):
        return self.tiles

    def set_groups(self, groups):
        """These, in place of those before; a tile can be in both."""
        tiles_now = [tile for _heading, tiles in groups for tile in tiles]
        for heading, tiles in self.groups:
            for widget in tiles + ([heading] if heading else []):
                if widget not in tiles_now:
                    widget.hide()
                    widget.deleteLater()
        self.groups, self.tiles = groups, tiles_now
        for heading, tiles in groups:
            for widget in tiles + ([heading] if heading else []):
                if widget.parent() is not self:
                    widget.setParent(self)
                widget.show()
        self._place()

    def _heading_height(self):
        return max((heading.sizeHint().height() for heading, _tiles in self.groups if heading), default=0)

    def _height(self, columns, tile):
        """All the groups, at ``tile`` high in ``columns``."""
        heading = self._heading_height()
        total = 0
        for index, (title, tiles) in enumerate(self.groups):
            rows = (len(tiles) + columns - 1) // columns
            total += SPACE_M if index else 0
            total += (heading + SPACE_S) if title else 0
            total += rows * tile + max(rows - 1, 0) * SPACE_M
        return total

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Resize:
            self._place()
        return False

    def _caption(self, side):
        """The height of the captions at ``side``. All the tiles alike, which
        is all the rows alike: the list decides it, not a time's glyphs."""
        line = self.tiles[0].title.sizeHint().height()  # (a time's height changes with its glyphs)
        return line if all(tile.one_line_width() <= side for tile in self.tiles) else 2 * line

    def _fit(self, width, height):
        """The columns and side of the tiles: the largest that show them all at
        once, or, if none do, the smallest that can be made out."""
        count = len(self.tiles)
        side_of = lambda columns: (width - SPACE_M * (columns - 1)) // columns
        for columns in range(1, count + 1):
            side = side_of(columns)
            if side >= LEAST_TILE and self._height(columns, side + SPACE_XS + self._caption(side)) <= height:
                # (no tile alone on a row, if they can all share one)
                narrower = side_of(count)
                if (
                    len(self.groups) == 1 and count == columns + 1 and narrower >= LEAST_TILE
                    and self._height(count, narrower + SPACE_XS + self._caption(narrower)) <= height
                ):
                    columns = count
                return columns, side_of(columns)
        # A busy date scrolls at about the size a less busy one fits at: the
        # tiles do not jump in size from one date to the next
        columns = max(1, (width + SPACE_M) // (LEAST_TILE + SPACE_M))
        return columns, side_of(columns)

    def _place(self):
        if not self.tiles:
            self.setMinimumHeight(0)
            return
        width = self.area.width() - SPACE_L  # (the margin, in which the scroll bar stands)
        columns, side = self._fit(width, self.area.height())
        caption = self._caption(side)
        two_lines = caption > self.tiles[0].title.sizeHint().height()
        height = side + SPACE_XS + caption
        heading_height = self._heading_height()
        top = 0
        for title, tiles in self.groups:
            if title:
                title.setGeometry(0, top, width, heading_height)
                top += heading_height + SPACE_S
            for index, tile in enumerate(tiles):
                row, column = divmod(index, columns)
                # (the last one ends where the page does: what is left over is in the gaps)
                left = round(column * (width - side) / (columns - 1)) if column else 0
                tile.two_lines(two_lines)
                tile.caption.setFixedHeight(caption)
                tile.setGeometry(left, top + row * (height + SPACE_M), side, height)
            top += (len(tiles) + columns - 1) // columns * (height + SPACE_M)
        self.setMinimumHeight(self._height(columns, height))
        self.keys_moved.emit()  # (the tile they are at was)


class ContextImagesTabMixin:
    """Builds the page Images and downloads what it shows.

    Mixed into :class:`NOAAEventsViewer`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``begin_job``, ``day_axis``, ``day_band``, ``download_queue``, ``end_job``,
    ``fetch_data``, ``files_coming``, ``go_to``, ``image_downloads``, ``image_savers``,
    ``image_viewers``, ``pages``, ``say``, ``shown_date``, ``update_job``
    """

    def _create_context_images_tab(self, images_tab):
        """The page ``images_tab``: the Sun that day, in tiles."""
        self.images_lookup = None  # the look-up of the images at the cursor
        self.day_images = None  # the list fetched for the date, as it came
        self.images_fetched = True  # False: the date came from the cache, and asked for nothing
        self.images_at = {}  # (date, time) -> the list looked up, for the session
        self.images_at_asked = {}  # and when that was, till the day is fetched again
        self.images_shown = []  # the images with a tile
        self._tiles_of = None  # the date and the time that the tiles are of
        self.images_when = None  # the time they were looked up for, None for noon
        self.image_groups = load_image_groups()  # the groups that are on
        self.radio_worker = None
        self.radio_day = None  # the date of what the radio archives said
        self.radio_images = []
        self.radio_notes = {}
        self.radio_kept = False  # whether that is what was kept here, and nobody asked them
        self.more_lookup = None  # the look-up of the layers of a group
        self.layers_asked = set()  # (date, time, title), once a session each
        self._queue_timer = QTimer(self)
        self._queue_timer.setSingleShot(True)
        self._queue_timer.setInterval(WAIT_FOR_THREADS_MS)
        self._queue_timer.timeout.connect(self._process_download_queue)

        images_layout = QVBoxLayout(images_tab)
        images_layout.setContentsMargins(0, 0, 0, 0)
        images_layout.setSpacing(SPACE_S)
        head, footer = QHBoxLayout(), QHBoxLayout()
        for line in (head, footer):
            line.setContentsMargins(0, 0, SPACE_L, 0)

        self.group_buttons = {}
        for key, name in ci.GROUPS:
            button = QCheckBox(name)
            button.setChecked(key in self.image_groups)
            button.setToolTip(self._group_tip(key))
            button.clicked.connect(lambda _on, k=key: self._group_toggled(k))
            self.group_buttons[key] = button
        # At the end of the groups' line: how many there are, of when, and the
        # way to those of another time
        said = QWidget()
        said.setFixedHeight(CONTROL_HEIGHT)
        said_layout = QHBoxLayout(said)
        said_layout.setContentsMargins(0, 0, 0, 0)
        said_layout.setSpacing(SPACE_XS)
        self.images_status = ActivityLabel()
        self.images_near = QLabel()
        for label in (self.images_status.label, self.images_near):
            label.setObjectName("SecondaryText")
        self.images_noon_btn = quiet_button("", self.display_day_images)
        self.images_cursor_btn = quiet_button("", self.show_images_at_cursor)
        for widget in (self.images_status, self.images_near, self.images_noon_btn, self.images_cursor_btn):
            said_layout.addWidget(widget)
        self.images_header = SharedLine(chips(list(self.group_buttons.values())), room=ROOM_TO_SAY)
        self.images_header.offer(said)
        head.addWidget(self.images_header)
        images_layout.addLayout(head)

        self.images_empty = empty_note("")
        images_layout.addWidget(self.images_empty, 1)

        self.images_scroll = QScrollArea()
        self.images_scroll.setWidgetResizable(True)
        self.images_scroll.setFrameShape(QFrame.NoFrame)
        self.images_grid = TileGrid(self.images_scroll)
        self.images_scroll.setWidget(self.images_grid)
        images_layout.addWidget(self.images_scroll, 1)

        # One line, whatever a list shows here: more would take height from
        # the tiles and re-tile them
        footer.setSpacing(SPACE_M)
        self.images_credits = {name: source_note(html) for name, html in IMAGE_CREDITS.items()}
        for note in self.images_credits.values():
            footer.addWidget(note)
        self.images_note = ElidedLabel()
        self.images_note.setObjectName("Hint")
        self.images_note.hide()
        footer.addWidget(self.images_note, 100)
        footer.addStretch(1)  # with no note, the sources stay together
        images_layout.addLayout(footer)

        self.day_axis.cursor_changed.connect(self._show_image_times)
        self.clear_context_images()

    @staticmethod
    def _group_tip(key):
        if key == "radio":
            return "SunDish, EOVSA, the Siberian Radioheliograph and OVRO-LWA"
        return ", ".join(ci.GROUP_MEMBERS[key])

    def _group_toggled(self, key):
        """A group on or off: its images are only looked up when it is on."""
        self.image_groups = {k for k, button in self.group_buttons.items() if button.isChecked()}
        save_image_groups(self.image_groups)
        if self.day_images is not None:
            self._ask_groups()  # first: the page says that they are coming
            self._show_current_list()

    def _show_current_list(self):
        when = self.images_when
        images = self.images_at.get((self.shown_date, when)) if when else self.day_images
        self.display_context_images(images, when)

    def clear_context_images(self):
        """Nothing fetched for the date: no tiles, nothing left of another date."""
        self.day_images = None
        self.leave_image_lookups()
        self._show_tiles([], [], None, "")

    def leave_image_lookups(self):
        """Forget what is being looked for (the date has gone, or the window)."""
        self._leave_images_lookup()
        self._leave_radio()
        self._leave_more_lookup()

    def _leave_radio(self):
        worker, self.radio_worker = self.radio_worker, None
        if worker is not None:
            abandon(worker)
            self.end_job("radio_images")

    def _leave_more_lookup(self):
        lookup, self.more_lookup = self.more_lookup, None
        if lookup is not None:
            abandon(lookup)
            self.end_job("images_more")

    def _ask_groups(self, only_cached=False, refresh=False):
        """Ask for what the groups that are on have yet to show. ``refresh``:
        on a Fetch, which asks again for a date that can still grow. The radio
        archives add to a recent one, too: ``RadioImages`` knows when it asked."""
        day = self.shown_date
        again = not only_cached and (
            self.radio_notes.get("trouble") or is_recent(day) and (refresh or self.radio_kept)
        )
        if "radio" in self.image_groups and (self.radio_day != day or again):
            self._ask_radio(day, only_cached, refresh)
        if not only_cached:
            self._ask_more_layers(day)

    def _ask_radio(self, day, only_cached, refresh=False):
        if self.radio_worker is not None:
            if self.radio_worker.day == day and not self.radio_worker.only_cached:
                return
            self._leave_radio()
        self.radio_worker = RadioImages(day, only_cached, refresh)
        self.radio_worker.found.connect(self._on_radio_found)
        self.radio_worker.finished.connect(lambda worker=self.radio_worker: self._on_radio_ended(worker))
        if not only_cached:
            self.begin_job("radio_images", "Finding the radio images…", self._cancel_radio)
        self.radio_worker.start()

    def _on_radio_ended(self, worker):
        if self.radio_worker is worker:
            self._leave_radio()
            if self.day_images is not None:
                self._show_current_list()  # it found nothing to say: nor can the tiles wait

    def _cancel_radio(self):
        self._leave_radio()
        if self.day_images is not None:
            self._show_current_list()

    def _on_radio_found(self, day, images, notes):
        kept = self.radio_worker is not None and self.radio_worker.only_cached
        self._leave_radio()
        if day != self.shown_date:
            return  # the date has changed since
        self.radio_day = day
        self.radio_images = images
        self.radio_notes = notes
        self.radio_kept = kept
        if self.day_images is not None:
            self._show_current_list()

    def _radio_tiles(self, when):
        """The radio images of the date to show at ``when``: dated by their
        own archive, so a look-up at a time leaves them, but for SRH."""
        if self.radio_day != self.shown_date:
            return []
        all_bands = all_eovsa_bands()
        usual = {f"EOVSA {band}" for band in ri.EOVSA_USUAL}
        shown = [i for i in self.radio_images if all_bands or not i.key.startswith("EOVSA") or i.key in usual]
        snapshot = ri.srh_image(self.shown_date, self.radio_notes.get("srh_stamps") or [], when)
        if snapshot is not None:
            movies = [i for i in shown if i.link]
            shown = [i for i in shown if not i.link] + [snapshot] + movies
        return shown

    def _ask_more_layers(self, day):
        when = self.images_when
        if self.more_lookup is not None:
            if (self.more_lookup.day, self.more_lookup.when) == (day, when):
                return
            self._leave_more_lookup()
        have = {image.title for image in (self.images_at.get((day, when)) if when else self.day_images) or []}
        layers = [
            entry for entry in ci.layers_of(self.image_groups)
            if entry[0] not in have
            and (day, when, entry[0]) not in self.layers_asked
            and day >= ci.FIRST_DATES.get(entry[0], day)
        ]
        if not layers:
            return
        self.more_lookup = MoreImages(day, when, layers)
        self.more_lookup.found.connect(self._on_more_found)
        self.more_lookup.failed.connect(lambda _message: self._leave_more_lookup())
        self.more_lookup.finished.connect(lambda lookup=self.more_lookup: self._on_more_ended(lookup))
        self.begin_job("images_more", f"Finding {counted(len(layers), 'more image')}…", self._leave_more_lookup)
        self.more_lookup.start()

    def _on_more_ended(self, lookup):
        if self.more_lookup is lookup:
            self._leave_more_lookup()

    def _on_more_found(self, day, when, images):
        self._leave_more_lookup()
        if day != self.shown_date:
            return  # the date has changed since
        # A layer that could not be looked up has no date, and is asked for again
        unknown = [image.title for image in images if ci.image_day(image) is None]
        images = [image for image in images if ci.image_day(image) is not None]
        if unknown and are_dated(images + (self.day_images or [])):
            self.say(f"Helioviewer could not be reached for {', '.join(unknown)}")
        self.layers_asked |= {(day, when, image.title) for image in images}
        if when:
            self.images_at[day, when] = (self.images_at.get((day, when)) or []) + images
        else:
            self.day_images = (self.day_images or []) + images
            if ci.has_its_own(self.day_images):  # (else it would pass for all there are, and nobody would ask for the others)
                keep(_noaa_cache.save_images, day, self.day_images)
        if when == self.images_when:
            self._show_current_list()

    def display_context_images(self, images, when=None):
        """Show the images of the date in ``images``, the list fetched for it
        or, with ``when`` (a time of day), the one looked up for that time.
        This is the one way in: only here does an image get a tile."""
        if when is None:
            self.day_images = images
        day = self.shown_date
        kept, left_out = ci.images_of_date(images, day)
        kept = [image for image in kept if self._group_on(image)]
        left_out = [image for image in left_out if self._group_on(image)]
        kept += ci.images_of_date(self._radio_tiles(when) if "radio" in self.image_groups else [], day)[0]
        if not self.image_groups:
            empty = "Choose a group of images above"
        elif self.image_groups == {"radio"} and self.radio_worker is not None:
            empty = f"Finding the radio images of {day}…"
        elif self.image_groups == {"radio"} and self.radio_day != day:
            empty = f"The radio images of {day} are not fetched"
        elif self.image_groups == {"radio"} and self.radio_notes.get("trouble"):
            empty = f"The radio images of {day} could not be fetched"
        elif self.image_groups == {"radio"}:
            empty = f"No radio images from {day}"
        elif are_dated(left_out):
            empty = f"No images from {day}"
        elif left_out:
            empty = f"The dates of the images of {day} could not be confirmed"
        elif not self.images_fetched:
            empty = f"The images of {day} are not fetched"
        else:
            empty = f"The images of {day} could not be fetched"
        self._show_tiles(kept, left_out, when, empty)

    def _group_on(self, image):
        """Whether ``image`` belongs to a group that is on, or to none."""
        group = ci.group_of(image)
        return not group or group in self.image_groups

    def display_fetched_images(self, images, fetched=True):
        """The list fetched for the date, or the one at the cursor if it is
        here: stepping days compares the same clock time. Not ``fetched`` is
        a date that was here already: what its groups lack is asked for once it
        has been on show for a moment."""
        self.day_images = images
        self.images_fetched = fetched
        self._leave_more_lookup()
        if fetched:
            self._ask_layers_again(None)
            self.images_at_asked = {at: asked for at, asked in self.images_at_asked.items() if at[0] != self.shown_date}
        self._ask_groups(only_cached=not fetched, refresh=fetched)  # first: the tiles say that they are coming
        self._show_fetched(images, fetched and are_dated(images))

    def _show_fetched(self, images, again):
        """``again``: those at the cursor are looked up once more, too."""
        day, when = self.shown_date, self._cursor_time()
        if (day, when) in self.images_at:
            self.display_context_images(self.images_at[day, when], when)
            if again and self.images_lookup is None:
                self._look_images_up(day, when)
        else:
            self.display_context_images(images)

    def _ask_layers_again(self, when):
        """A fresh list, of noon or of the time ``when``, has only the
        essentials: what the last one gained is asked for again."""
        self.layers_asked = {asked for asked in self.layers_asked if asked[:2] != (self.shown_date, when)}

    def display_day_images(self):
        self.day_band.setFocus()  # the button goes, and the arrow keys stay on the cursor
        self._leave_images_lookup()  # (of a time chosen before)
        self.display_context_images(self.day_images)
        self._ask_more_layers(self.shown_date)

    def _show_tiles(self, images, left_out, when, empty_text):
        if self.images_lookup is not None and self.images_lookup.day != self.shown_date:
            self._leave_images_lookup()
        self.leave_image_downloads()
        self.images_loaded = self.images_failed = 0
        self.images_total = len(images)
        self.images_shown = images
        self.images_when = when
        self.images_status.stop()
        self.images_status.setVisible(bool(images))
        not_yet = ci.not_started(self.shown_date, self.image_groups) if self.shown_date else []
        self.images_note.setText(left_out_text(left_out, not_yet))
        self.images_note.setToolTip(self.images_note.text().replace(" · ", "\n"))
        self.images_note.setVisible(bool(left_out or not_yet))
        said = self._radio_said()[0]
        if said and "radio" in self.image_groups:
            empty_text = f"{empty_text}\n{' · '.join(said)}"
        self.images_empty.setText(empty_text)
        self.images_empty.setVisible(not images)
        self.images_scroll.setVisible(bool(images))

        near = datetime.combine(self.shown_date, when or ci.NOON) if self.shown_date else None
        # The same list, longer or shorter: a tile whose image has come stays
        here = {id(tile.image): tile for tile in self.images_grid.tiles if tile.label.pixmap() is not None}
        if self._tiles_of != (self.shown_date, when):
            self._tiles_of, here = (self.shown_date, when), {}
        tiles = []
        for img in images:
            tile = here.get(id(img))
            if tile is not None:
                self.images_loaded += 1
                tiles.append(tile)
                continue
            tile = self._make_tile(img, near, when)
            tiles.append(tile)
            # On disk it shows at once: a thread for each would blank the tiles
            image = self._cached_thumbnail(img)
            if image is not None:
                self._show_tile_image(tile.label, image)
                self.images_loaded += 1
            else:
                tile.label.start_loading("Waiting…")
                self.download_queue.append(
                    (img.thumb_url, tile.label, img.page_url, thumbnail_key(img), self.shown_date)
                )
        self._set_grid(images, tiles)

        credits = {img.credits for img in images} or {"Helioviewer"}
        for name, note in self.images_credits.items():
            note.setVisible(name in credits)

        self._show_image_times()
        if images:
            self._show_images_progress()
            self._process_download_queue()

    def _make_tile(self, img, near, when):
        caption = caption_time(img, near, noon=when is None)
        tile = ImageTile(tile_title(img), *caption, "\n".join(image_details(img, near)), self.images_grid)
        tile.image = img
        if is_lwa_movie(img):
            tile.label.setToolTip("Click to play the movie in Images of the Sun")
        elif img.link:
            tile.label.setToolTip("Click to open the movie")
        if img.key.startswith("EOVSA"):
            tile.label.check = tile.check_map
        tile.label.clicked.connect(lambda: self._open_image(img))
        tile.setContextMenuPolicy(Qt.CustomContextMenu)
        tile.customContextMenuRequested.connect(lambda pos: self._show_tile_menu(tile, pos, img))
        return tile

    def _cached_thumbnail(self, img):
        """A file that cannot be read is no thumbnail: it is fetched again."""
        cached = _noaa_cache.load_thumbnail(self.shown_date, thumbnail_key(img))
        if cached is None and not img.key and self.images_when is None:
            # Saved before the time was part of the name: of this image of noon, if the day was over
            cached = _noaa_cache.load_thumbnail(self.shown_date, img.title)
            if cached is not None and saved_early(cached, self.shown_date):
                cached = None
        try:
            return thumbnail_image(cached.read_bytes()) if cached else None
        except OSError as e:
            logger.info("Could not read the thumbnail %s: %s", cached, e)
            return None

    def _set_grid(self, images, tiles):
        """The tiles of ``images`` under their groups, in the groups' order and
        each in its place in the group. Images in no group come last, with no
        heading."""
        members = {}
        for image, tile in sorted(zip(images, tiles), key=lambda pair: ci.place_in_group(pair[0])):
            members.setdefault(ci.group_of(image), []).append(tile)
        if "radio" in self.image_groups and self._radio_said()[0]:
            members.setdefault("radio", [])  # what it has to say, even with no image to show
        groups = [(GroupHeading(name, *self._group_says(key)), members[key]) for key, name in ci.GROUPS if key in members]
        if "" in members:
            groups.append((None, members[""]))
        self.images_grid.set_groups(groups)

    def _group_says(self, key):
        """What a group's heading says, and its links."""
        if key != "radio":
            return [GROUP_HINTS[key]] if key in GROUP_HINTS else [], []
        said, notes = self._radio_said()
        links = []
        nearest = notes.get("nearest_sundish")
        if nearest:
            links.append(link_button(f"Nearest SunDish map: {nearest}", lambda: self._go_to_map(nearest), flush=True))
        if self.radio_day == self.shown_date and any(i.key.startswith("EOVSA") for i in self.radio_images):
            words = f"Usual {len(ri.EOVSA_USUAL)} EOVSA bands" if all_eovsa_bands() else f"All {len(ri.EOVSA_BANDS)} EOVSA bands"
            links.append(link_button(words, self._toggle_eovsa_bands, flush=True))
        return said, links

    def _go_to_map(self, day):
        """To another date: a step, so its data is asked for here."""
        self.go_to(date.fromisoformat(day))

    def _radio_said(self):
        """What the radio archives said of the date on show, and all they noted."""
        notes = self.radio_notes if self.radio_day == self.shown_date else {}
        return notes.get("said") or [], notes

    def _toggle_eovsa_bands(self):
        save_all_eovsa_bands(not all_eovsa_bands())
        self.day_band.setFocus()
        self._show_current_list()

    def _open_image(self, img):
        """A tile's click: the large view, OVRO-LWA's movie in Images of the
        Sun, or another movie in the web browser."""
        if is_lwa_movie(img):
            self._play_lwa_movie(img)
        elif img.link:
            QDesktopServices.openUrl(QUrl(img.link))
        else:
            self.show_high_res_image(img)

    def _play_lwa_movie(self, img):
        """The movie's frames from its first to its last, at their own times,
        in Images of the Sun, opened at the time marked."""
        from .. import helioviewer_lwa as lwa

        self._open_browser(at=self._cursor_datetime(), instrument=lwa.ALL_BANDS, movie_day=img.proved_day)

    def _open_in_browser(self, img):
        """Images of the Sun, on the same instrument at the same time."""
        self._open_browser(at=ci.image_moment(img), instrument=img.title)

    def _cursor_datetime(self):
        """The cursor on the day shown, as a naive UTC datetime, or None."""
        cursor = self._cursor_time()
        if cursor is None or self.shown_date is None:
            return None
        return datetime.combine(self.shown_date, cursor)

    def _open_browser(self, **target):
        """Images of the Sun (Helioviewer) on ``target``; a time chosen there moves this window's cursor."""
        try:
            with busy("Opening Images of the Sun…", self):
                from ..helioviewer_browser import open_helioviewer

                browser = open_helioviewer(self.window(), **target)
        except Exception:
            not_opened(self, "Images of the Sun")
            return None
        browser.time_chosen.connect(self._time_chosen_in_browser)
        return browser

    def _time_chosen_in_browser(self, when):
        """The browser's cursor, on the band here when it is on the day shown."""
        if self.shown_date is None or when is None or when.date() != self.shown_date:
            return
        self.day_axis.set_cursor(clock_hours(when), exact=True)

    def _show_tile_menu(self, tile, pos, img):
        menu = QMenu(tile)
        if is_lwa_movie(img):
            menu.addAction("Play in Images of the Sun", lambda: self._open_image(img))
            menu.addAction("Open in the web browser", lambda: QDesktopServices.openUrl(QUrl(img.link)))
        elif img.link:
            menu.addAction("Open the movie", lambda: self._open_image(img))
        else:
            menu.addAction("Open large", lambda: self.show_high_res_image(img))
            if self._goes_under(img):
                why_not = why_not_under(self)
                under = menu.addAction("Put under my image", lambda: self.put_under(img))
                under.setEnabled(not why_not)
                under.setToolTip(why_not or UNDER_TIP)
                menu.setToolTipsVisible(True)
            if img.source_id is not None and ci.image_moment(img) is not None:
                menu.addAction("Open in Images of the Sun", lambda: self._open_in_browser(img))
            menu.addAction("Save image…", lambda: self.save_high_res_image(img))
        if img.source_page:
            menu.addAction("Open source page", lambda: QDesktopServices.openUrl(QUrl(img.source_page)))
        menu.exec_(tile.mapToGlobal(pos))

    # --- into the main window

    def _goes_under(self, img):
        """Whether ``img`` can lie under a radio image: Helioviewer has the file
        of it, it was taken from where the Earth is, and there is a main window."""
        known = img.source_id in KNOWN_BY_ID and ci.image_moment(img) is not None
        return known and not img.view and main_window(self) is not None

    def put_under(self, img, large=None):
        """``img``, as its archive has it, under the radio image of the main
        window, in one picture with it, once its file has come. ``large`` is the
        view it was asked for in, if that is not this window."""
        moment, source = ci.image_moment(img), KNOWN_BY_ID[img.source_id]
        key = f"under {source.name} {moment}"
        if key in self.files_coming:
            return
        words = f"Fetching the file of {source.name}…"
        if large is None:
            self.begin_job(key, words, lambda: self._leave_file(key))
            over = partial(self.end_job, key)
        else:
            over = begin_activity(words, large, blocking=False, stop=lambda: self._leave_file(key)).finish
            large.closed.connect(lambda: self._leave_file(key))
        file = ArchiveFile(source, moment)
        self.files_coming[key] = file, over
        file.came.connect(lambda path, error: self._file_came(key, img, large, path, error))
        file.start()

    def _leave_file(self, key):
        """A file is not on its way any more; None if it was not."""
        file, over = self.files_coming.pop(key, (None, None))
        if file is not None:
            abandon(file)
            over()
        return file

    def _file_came(self, key, img, large, path, error):
        file = self._leave_file(key)
        if file is None:
            return
        name = file.source.name
        if error is not None:
            fault(large or self, f"The file of {name} could not be fetched", hv.plain_error(error, ""), ("Try again", lambda: self.put_under(img, large)))
            return
        when_free(lambda: self._put_file_under(file, path, large), self)

    def _put_file_under(self, file, path, large):
        kind = "corona" if file.source.sees_corona else "euv"
        for words in into_viewer(put_under, self, path, file.frame, file.source.name, kind=kind):
            there = large is not None and not sip.isdeleted(large)
            toast(large if there else self, *words, tone="info")

    def _cursor_time(self):
        """The cursor as a time of day, to the minute, or None."""
        if self.day_axis.cursor is None:
            return None
        hours, minutes = divmod(min(round(self.day_axis.cursor * 60), 1439), 60)
        return time(hours, minutes)

    def _show_image_times(self):
        """What the tiles are near, and how to get those of another time."""
        when = self.images_when or ci.NOON
        cursor = self._cursor_time()
        text = ""
        if any(ci.image_moment(image) for image in self.images_shown):
            text = f"near {when:%H:%M} UTC"
        elif any(image.credits == "SolarMonitor" for image in self.images_shown):
            text = "SolarMonitor gives the date, not the time"
        self.images_near.setText(text)

        self.images_noon_btn.setText(f"Show images at {ci.NOON:%H:%M}")
        self.images_noon_btn.setToolTip("The day's own images, those nearest to noon")
        self.images_noon_btn.setVisible(self.images_when is not None)
        # (the noon list has a button of its own)
        offer = self.day_images is not None and cursor is not None and cursor not in (when, ci.NOON)
        self.images_cursor_btn.setVisible(offer)
        if offer:
            minutes = (cursor.hour - when.hour) * 60 + cursor.minute - when.minute
            self.images_cursor_btn.setText(f"Show images at {cursor:%H:%M}")
            self.images_cursor_btn.setToolTip(
                "The images nearest to the time marked. "
                f"Those on show are from {span_text(minutes)} {'before' if minutes > 0 else 'after'} it"
            )
            self.images_cursor_btn.setEnabled(self.images_lookup is None)

    def show_images_at_cursor(self):
        """The images nearest the cursor. A dozen requests, so only when asked."""
        when = self._cursor_time()
        day = self.shown_date
        if when is None or self.images_lookup is not None:
            return
        self.day_band.setFocus()  # the button goes, and the arrow keys stay on the cursor
        if (day, when) in self.images_at:
            self.display_context_images(self.images_at[day, when], when)
            if not is_due(self.images_at_asked.get((day, when)), day):
                self._ask_more_layers(day)
                return
        self._look_images_up(day, when)

    def _look_images_up(self, day, when):
        label = f"Images at {when:%H:%M}…"
        self.images_lookup = ImagesNearTime(day, when)
        self.images_lookup.looked_up.connect(
            lambda done, total: self.update_job("images_at", f"{label} {done} of {total}")
        )
        self.images_lookup.found.connect(lambda images: self._on_images_found(day, when, images))
        self.images_lookup.failed.connect(lambda detail: self._on_images_lookup_failed(when, detail))
        self.begin_job("images_at", label, self._leave_images_lookup)
        self.images_lookup.start()
        self._show_image_times()

    def _leave_images_lookup(self):
        """The look-up is over or no longer wanted; a cancel gets here too."""
        lookup, self.images_lookup = self.images_lookup, None
        if lookup is not None:
            abandon(lookup)
            self.end_job("images_at")
            self._show_image_times()

    def _on_images_found(self, day, when, images):
        self._leave_images_lookup()
        if not ci.images_of_date(images, day)[0]:
            # (not kept: this may only be the connection)
            self.say(f"No images found near {when:%H:%M} on {day}")
            return
        self.images_at[day, when] = images
        self.images_at_asked[day, when] = now()
        self._leave_more_lookup()
        self._ask_layers_again(when)
        self.display_context_images(images, when)
        self._ask_more_layers(day)

    def _on_images_lookup_failed(self, when, detail):
        self._leave_images_lookup()
        logger.warning("The images at %s could not be looked up: %s", when, detail)
        fault(
            self, f"The images at {when:%H:%M} could not be looked up", detail,
            ("Try again", self.show_images_at_cursor), about="images_at",
        )

    def leave_image_downloads(self):
        """Forget the images under way and waiting (the labels they were for
        are going, or the window is)."""
        for loader in self.image_downloads.values():
            abandon(loader)
        self.image_downloads = {}  # Active ones
        self.download_queue = []  # Waiting ones
        self._queue_timer.stop()

    def _show_images_progress(self):
        done = self.images_loaded + self.images_failed
        if done < self.images_total:
            self.images_status.start(f"Loading images… {done} of {self.images_total}")
        elif self.images_failed:
            self.images_status.stop(f"{self.images_loaded} of {self.images_total} images")
        else:
            self.images_status.stop(counted(self.images_total, "image"))

    def show_high_res_image(self, img_obj):
        """The image large, in a window of its own."""
        moment = ci.image_moment(img_obj)
        viewer = FullImageViewer(
            None, img_obj.title, img_obj.page_url, event_date=ci.image_day(img_obj) or self.shown_date,
            when=f"{moment:%Y-%m-%d %H:%M:%S} UTC" if moment else str(ci.image_day(img_obj) or ""),
            note=" · ".join(filter(None, about(img_obj))), file_name=self._file_name(img_obj),
        )
        if self._goes_under(img_obj):
            under = viewer.add_step(quiet_button("Put under my image", lambda: self.put_under(img_obj, viewer)))

            def offer():
                why_not = why_not_under(self)
                under.setEnabled(not why_not)
                under.setToolTip(why_not or UNDER_TIP)

            viewer.came_forward.connect(offer)  # (a radio image may have been opened or closed)
            offer()
        if img_obj.source_id is not None and moment is not None:
            way = viewer.add_step(quiet_button("Images of the Sun", lambda: self._open_in_browser(img_obj)))
            way.setToolTip(f"{img_obj.title} at this time in Helioviewer, for a movie or the images before and after it")
        self._show_window(viewer)

    def _show_window(self, viewer):
        """``viewer``, a window of its own, kept until it is closed."""
        viewer.setAttribute(Qt.WA_DeleteOnClose)
        self.image_viewers.append(viewer)
        viewer.closed.connect(lambda: self._cleanup_viewer(viewer))
        viewer.show()

    def _cleanup_viewer(self, viewer):
        """Safely remove viewer reference."""
        try:
            if viewer in self.image_viewers:
                self.image_viewers.remove(viewer)
        except RuntimeError:
            pass

    def _file_name(self, img_obj):
        """What an image is saved as, in the archive's own format."""
        stamp = f"{self.shown_date:%Y%m%d}"
        moment = ci.image_moment(img_obj)
        if (self.images_when is not None or img_obj.key) and moment is not None:
            stamp = f"{moment:%Y%m%d_%H%M}"  # one image of several from the date
        title = re.sub(r"[^\w.-]+", "_", img_obj.title)  # a title can hold a ?
        return f"{title}_{stamp}{'.jpg' if 'ext=jpg' in img_obj.page_url else '.png'}"

    def save_high_res_image(self, img_obj):
        """The whole image as a file, with no look at it before."""
        name = self._file_name(img_obj)
        suffix, kind = (".jpg", "JPEG image (*.jpg)") if name.endswith(".jpg") else (".png", "PNG image (*.png)")
        file_path, _ = ask_save_path(self, "Save image", name, kind, suffix)

        if file_path in self.image_savers:
            self.say(f"{os.path.basename(file_path)} is still being saved")
        elif file_path:
            self._start_saving(img_obj, file_path)

    def _start_saving(self, img_obj, file_path):
        """The window stays free meanwhile: this can take a while."""
        saver, begun = ImageSaver(img_obj.page_url, file_path, ci.image_day(img_obj) or self.shown_date), monotonic()
        self.image_savers[file_path] = saver
        label = f"Saving {img_obj.title}…"
        self.begin_job(file_path, label, lambda: self._cancel_save(file_path))
        saver.received.connect(
            lambda done, total: self.update_job(file_path, f"{label} {progress_text(done, total)}")
        )
        saver.saved.connect(lambda path: self._on_image_saved(path, begun))
        saver.error.connect(lambda message: self._on_save_error(img_obj, file_path, message, saver.unwritten, begun))
        saver.start()

    def _leave_saver(self, file_path):
        """Forget the save of ``file_path``; False if it was cancelled. Even a
        saver that has said how it ended is still running, so ``abandon`` it."""
        saver = self.image_savers.pop(file_path, None)
        if saver is None:
            return False
        abandon(saver)
        return True

    def _cancel_save(self, file_path):
        self._leave_saver(file_path)

    def _on_image_saved(self, file_path, begun=None):
        if not self._leave_saver(file_path):
            return
        self.end_job(file_path)
        toast(self, "Image saved", path=file_path, begun=begun)

    def _on_save_error(self, img_obj, file_path, message, unwritten=None, begun=None):
        """The image did not come, or its file could not be written (``unwritten``, why)."""
        if not self._leave_saver(file_path):
            return
        self.end_job(file_path)
        if unwritten is not None:
            not_saved(self, file_path, unwritten, lambda: self.save_high_res_image(img_obj), begun)
            return
        why = image_problem(message)
        fault(
            self, f"{os.path.basename(file_path)} could not be saved", message if why == NOT_LOADED else why,
            ("Try again", lambda: self._start_saving(img_obj, file_path)), about=SAVING, begun=begun,
        )

    def _process_download_queue(self):
        """Start next downloads if under limit. A stalled download cannot be
        stopped, so those left behind count too, however often the tiles change.
        Nothing is downloaded that nobody looks at."""
        if self.pages.name() != IMAGES:
            return
        if self.download_queue and abandoned(ThumbnailLoader) >= MOST_LEFT_BEHIND:
            self._queue_timer.start()
            return
        while len(self.image_downloads) < MAX_CONCURRENT and self.download_queue:
            self._start_download(*self.download_queue.pop(0))

    def _start_download(self, url, label, page_url, title, day):
        try:
            label.start_loading("Loading…")
        except RuntimeError:
            return  # the card has gone
        kind = MovieStillLoader if url.endswith(".mp4") else ThumbnailLoader
        loader = kind(url, page_url, day, title)  # (a queued one can outlast its date)
        loader.ready.connect(lambda image, l=label: self._on_image_loaded(image, l))
        loader.error.connect(lambda err, l=label: self._on_image_error(err, l))

        # Cleanup and process next on finish
        loader.finished.connect(self._on_download_finished)

        # Keep reference
        self.image_downloads[id(loader)] = loader
        loader.start()

    def _on_download_finished(self):
        """Handle download thread finish (cleanup and next)."""
        try:
            sender = self.sender()
            if sender is not None and self.image_downloads.pop(id(sender), None) is None:
                return  # one left behind by a later fetch

            self._show_images_progress()
            self._process_download_queue()
        except RuntimeError:
            pass

    @staticmethod
    def _show_tile_image(label, image):
        label.setPixmap(QPixmap.fromImage(squared(image)))
        if label.check is not None:
            label.check(image)

    def _on_image_loaded(self, image, label):
        """Show a card's image."""
        try:
            label.stop_loading()
            if image is not None:
                self._show_tile_image(label, image)
                self.images_loaded += 1
            else:
                label.setText("This image could not be read")
                self.images_failed += 1
        except RuntimeError:
            # Widget deleted, ignore
            pass

    def _on_image_error(self, error_msg, label):
        """Handle download error."""
        self.images_failed += 1
        try:
            label.stop_loading()
            label.setText(image_problem(error_msg))
        except RuntimeError:
            pass
