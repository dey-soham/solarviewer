"""
Opening files and stepping through a folder (of this computer or a server).
"""

import fnmatch
import glob
import logging
from contextlib import nullcontext
from functools import partial
import os
import posixpath
import re
import threading
import time
from itertools import islice
from typing import NamedTuple

from PyQt5 import sip
from PyQt5.QtCore import QObject, QTimer, pyqtSignal

from ..processing.companions import frequency_folders
from ..processing.fits_io import (
    IMAGE,
    SPECTRUM,
    casa_table_type,
    fits_kind,
    is_casa_image,
    is_folder,
    named_as_fits,
    still_being_written,
)
from ..processing.image_meta import file_signature
from ..processing.plot_style import clear_figure
from ..ui.activity import begin_activity
from ..ui.background import Cancelled, run_in_thread
from ..ui.busy import waiting
from ..ui.errors import show_error
from ..ui.open_image import choose_to_open
from ..ui.previews import drawer
from ..ui.recent_files import forget_image, keep_picture, remember_image
from ..ui.widgets import as_typed
from .finding import OR, how_chosen, lets_through
from .places import menu_path
from .region_commands import REGIONS, is_region_file
from .session import SESSION, SUFFIX, Files

logger = logging.getLogger(__name__)

# A key's step this soon after the last one ended (s) came in behind it
STEP_BEHIND_S = 0.015
AHEAD_MS = 1000  # an image is opened and drawn: time to find the Sun on it, and to get ready to turn it
# What a step gets from _load_file_index for a file that holds no image to show
PASSED_OVER = "passed over"
KIND_ALONE = re.compile(r"\*(\.[^.*?[]+(\.[gf]z)?)?")  # *.fits, *.fits.fz or *: a filter by the kind of file


def _own_pattern(path):
    """The glob of what is named like ``path``: by its extension, as written
    (.FITS, .fit, .fits.gz, .im), or anything if it has none."""
    stem, extension = os.path.splitext(os.path.basename(path))
    if extension.lower() in (".gz", ".fz"):
        extension = os.path.splitext(stem)[1] + extension
    return f"*{glob.escape(extension)}"


def images_listed(entries):
    """The images among the ``entries`` of a server's folder, in the order in which
    they are stepped through."""
    from ..remote.browser_parts import IMAGES, kind_of

    images = [entry for entry in entries if not entry.name.startswith(".") and kind_of(entry) in IMAGES]
    return sorted(images, key=lambda entry: entry.name.lower())


def images_as_named(path, entries):
    """The paths of those of them that are named like ``path``: what the steps go
    through once that is open."""
    pattern = _own_pattern(path)
    return [entry.path for entry in images_listed(entries) if fnmatch.fnmatch(entry.name, pattern)]


def images_beside(path, pattern=""):
    """The images in the folder of ``path`` that the glob ``pattern`` lets
    through; without one, those that are named like it. It is one itself, whatever
    it is called."""
    folder, name = os.path.split(path)
    return _images_in_folder(folder or ".", pattern or _own_pattern(path), {os.path.join(folder or ".", name)})


def _images_in_folder(folder, pattern, known=()):
    """The FITS files and CASA images in ``folder`` matching the glob
    ``pattern``, sorted. On a thread: a network disk can take its time.
    ``known`` are images found in it before, taken as such again."""
    return sorted(_find_images(folder, pattern, known))


def more_beside(path):
    """Whether the folder of the image ``path`` has another one named like
    it. On a thread, too."""
    return len(list(islice(_find_images(os.path.dirname(path) or ".", _own_pattern(path)), 2))) > 1


def _find_images(folder, pattern, known=()):
    with os.scandir(folder) as entries:
        passes = lets_through(pattern)
        for entry in entries:
            # (macOS leaves a ._sun.fits beside each sun.fits on a disc: no image, and hidden)
            if not passes(entry.name) or entry.name.startswith(".") and entry.path not in known:
                continue
            # (which are folders comes with the listing: nothing more is
            # asked of the disk for a file, nor for an image known)
            if entry.path in known or (
                is_casa_image(entry.path) if is_folder(entry) else named_as_fits(entry.name)
            ):
                yield entry.path


def _has_images(folder):
    """Whether there are any in ``folder``: in one that is closed to the user there
    are none for it."""
    try:
        return any(_find_images(folder, "*"))
    except OSError:
        return False


# What opens the CASA tables that hold no image, by their type
_TABLE_USE = {
    "Measurement Set": f"a Measurement Set, not an image. {menu_path('create spectra')} "
    "makes a dynamic spectrum of it.",
    "Calibration": f"a calibration table, not an image. {menu_path('calibration tables')} "
    "shows it.",
}


def what_to_open(path):
    """What opening the local ``path`` means, as (kind, path): IMAGE,
    SPECTRUM, SESSION or REGIONS, and the file to open, which for a folder is
    the first image in it, else the first dynamic spectrum, else the first file
    named like one (to be told what is wrong with it); and for one that has
    folders of images at several frequencies the first image at the middle one.
    Or (None, why there is nothing to open, for the user). Reads folders and
    headers, so on a thread."""
    name = os.path.basename(path.rstrip("/")) or path
    try:
        os.stat(path)
    except (FileNotFoundError, NotADirectoryError, ValueError):  # (the last: it can be no path)
        return None, f"{path} does not exist."
    except OSError as e:  # (it is in a folder closed to the user)
        return None, f"{path} could not be opened: {e.strerror or e}."
    if path.lower().endswith(SUFFIX) and not os.path.isdir(path):
        return SESSION, path
    if is_region_file(path) and not os.path.isdir(path):
        return REGIONS, path
    if not os.path.isdir(path) or is_casa_image(path):
        return (SPECTRUM if fits_kind(path) == SPECTRUM else IMAGE), path
    table = casa_table_type(path)
    if table:
        return None, f"{name} is {_TABLE_USE.get(table, 'a CASA table, not an image.')}"
    try:
        images = _images_in_folder(path, "*")
        with os.scandir(path) as entries:
            folders = any(map(is_folder, entries))
    except OSError as e:
        return None, f"The folder {name} could not be read: {e.strerror or e}."
    others = {}
    for image in images:
        kind = fits_kind(image)
        if kind == IMAGE:
            return IMAGE, image
        others.setdefault(kind or IMAGE, image)
    for kind in (SPECTRUM, IMAGE):
        if kind in others:
            return kind, others[kind]
    of_frequencies = [folder for _mhz, folder in sorted(frequency_folders(path)) if _has_images(folder)]
    if of_frequencies:
        return what_to_open(of_frequencies[len(of_frequencies) // 2])
    return None, f"The folder {name} holds no FITS files or CASA images" + (
        ". The folders in it are not looked into." if folders else "."
    )


def _image_to_step_to(paths, unreadable):
    """The first of ``paths`` a step can show, as its place in them (None if
    there is none), and one that is still being written, if any was passed
    over ("" if not). Dynamic spectra have a viewer of their own, files may
    have gone, and those in ``unreadable`` (path: file_signature when they
    would not open) have been tried unless they changed since. Reads the
    files' headers, so on a thread."""
    unfinished = ""
    for place, path in enumerate(paths):
        if not os.path.exists(path):
            continue
        if path in unreadable and unreadable[path] == file_signature(path):
            continue
        if still_being_written(path):
            unfinished = unfinished or path
        elif fits_kind(path) != SPECTRUM:
            return place, unfinished
    return None, unfinished


class FolderLook(QObject):
    """One listing of a folder on a thread, while its pane goes on: hands
    ``listed(self, images)`` over on the window's thread (images None if the
    folder could not be read)."""

    listed = pyqtSignal(object, object)
    _running: set = set()  # kept from the garbage collector until they end

    def __init__(self, folder, pattern, files, waiting):
        super().__init__()
        self.folder, self.pattern = folder, pattern
        self.files = files  # the pane's list when it began
        self.waiting = waiting  # who to tell what is new
        self.next = None  # who asked since: for another look after this one

    def start(self):
        FolderLook._running.add(self)
        self.listed.connect(lambda look, _images: FolderLook._running.discard(look))
        threading.Thread(target=self._list, name="look-at-folder", daemon=True).start()

    def _list(self):
        try:
            images = _images_in_folder(self.folder, self.pattern, set(self.files))
        except OSError as e:
            logger.info(f"Could not list {self.folder}: {e}")
            images = None
        self.listed.emit(self, images)


class ServerImage(NamedTuple):
    """An image on a server, of which a tab shows the copy fetched here."""

    server: str  # as its copies are kept (remote.file_cache.server_name)
    account: str  # "me@server"
    path: str  # on the server
    copy: str  # here

    @property
    def place(self):
        """Where it is, as the path field says it: "me@server:/data/a.fits"."""
        return f"{self.account}:{self.path}"

    @classmethod
    def of(cls, connection, path, copy):
        """The file ``path`` of the server ``connection`` is to, fetched to
        ``copy``."""
        from ..remote.file_cache import server_name

        return cls(server_name(connection), connection.connection_info, path, copy)


class FileNavigationMixin:
    """Opening an image and its folder, the steps through that, and which of its files they go through.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``_against``, ``canvas``, ``closed``, ``close_overview``, ``compared``, ``composite_waits``,
    ``content_changed``, ``converted_to``, ``current_image_data``, ``current_rms_box``, ``dir_entry``,
    ``display_to_hold``, ``end_passing``, ``figure``, ``_filter_btn``, ``find_the_sun_ahead``,
    ``_first_file_btn``, ``given_in_unit``, ``image_frequency``, ``image_plot``, ``imagename``, ``invalidate_contours``, ``is_in_time``,
    ``_known_beside``, ``_last_file_btn``, ``load_label``, ``_load_target_size``, ``_next_file_btn``,
    ``offer_highest``, ``on_visualization_changed``, ``overview_asked``, ``own_name``, ``page``, ``place_in_list``,
    ``place_on_screen``, ``plane``, ``_plane_asked``, ``plane_count``, ``_plane_read``, ``_playlist_btn``, ``_prev_file_btn``,
    ``range_by_hand``, ``range_rule``, ``ready_for_solar_xy``, ``_refresh_overview_button``, ``_reset_hpc_state``, ``_server_image``,
    ``settle_composite``, ``_settle_marks``,
    ``show_status_message``, ``show_time_page``, ``show_view``, ``source_folder``, ``source_path``,
    ``steps_in_time``, ``stokes_combo``, ``sun_limit``, ``threshold_entry``, ``timeline``,
    ``update_tab_name_from_path``, ``_view_kind``, ``_view_left``, ``window``, ``with_range_note``
    """

    # Remote folder listings still running (one replaced by a newer listing
    # runs on to its end), kept from the garbage collector until they end:
    # a QThread dropped while it runs aborts the app
    _remote_listings: set = set()
    # The download stopped last, which ends only at its next data, so
    # kept likewise (see _await_ending_download)
    _ending_download = None
    _arriving = None  # the ServerImage whose copy is being opened (_open_from)
    _folder_unlisted = False  # the server's folder could not be listed
    _step_view = None  # what the pane showed when the step under way began (a sky_view.KeptView)
    _step_display = None  # the display that a step under way keeps (a _shown_display)
    _step_rule = None, False  # ...and how its range was found: range_rule, range_by_hand
    _step_given = None  # the unit it began in, and what was given in that (given_in_unit)
    _view_due = None  # (the file shown, the sky frame and unit it could not be converted to: the next ones are)
    _passing_image = False  # the marks wait for the converted image (MarksMixin._carry_marks)
    state_before = None  # ...and all of it, as a session has it, if that ends in a converted view
    _last_step_end = 0.0  # when the last step ended
    _step_settling = False  # ...with the keys pressed during it yet to come
    _folder_look = None  # the FolderLook under way (refresh_file_list)
    _unreadable = None  # path: file_signature of files steps pass over
    _finder = None  # the card that finds an image, once it was open

    def _stepped(self, kind):
        """The page hears of a step ("prev", "next", "first", "last"): the
        panes following this one step too (core/compare_sync.py). The
        keys [ ] { } are the page's, for its active pane."""
        page = getattr(self, "page", None)
        if page is not None:
            page.sync.frame_stepped(self, kind)

    def select_file_or_directory(self):
        """Ask for what to open among the files of this computer; while a server is
        connected, its files are at a switch in the same window."""
        folder, image = self.source_folder(), self.source_path()
        start = image if image and os.path.dirname(os.path.abspath(image)) == folder else folder
        if self._is_remote_mode:
            start = ""  # (its image is a copy, which nobody looks for: where one was opened last)
        connection = getattr(self.window(), "remote_connection", None)
        if connection is not None and connection.is_connected():
            self._select_remote_file(self.window(), "computer", start)
        else:
            self._open_chosen(choose_to_open(self, start))

    def _open_chosen(self, paths):
        """Open these files of this computer, or this folder of images."""
        if len(paths) == 1:
            self.open_path(paths[0], chosen=True)
        elif paths:
            self.window().open_paths(paths)

    def open_path(self, path, chosen=False):
        """Open ``path`` where it belongs: an image in this tab, a dynamic
        spectrum in the Dynamic Spectrum Viewer (see the window's
        ``open_path``)."""
        main_window = self.window()
        if hasattr(main_window, "open_path"):
            return main_window.open_path(path, tab=self, chosen=chosen)
        return self.open_image_path(path)

    def _look_ahead(self):
        """What is likely to be asked for next is made ready, beside the window's thread."""
        self.find_the_sun_ahead()
        self.ready_for_solar_xy()

    def open_image_path(self, path):
        """Show the local image ``path`` (a FITS file or CASA image) in this
        tab. Returns whether it loaded (None if the user cancelled); if so it
        goes first in Open Recent."""
        start_time = time.time()
        # In a page, the image opens to the frame and view of the panes it
        # follows (once its folder is scanned: a conversion renames it)
        page = getattr(self, "page", None)
        self.timeline.look_beside(path)
        asked = self.overview_asked
        # (one piece of work till its folder is listed: what waits for the end
        # of that would take the image for one of the folder before)
        with page.sync.joining(self) if page is not None else nullcontext(), waiting():
            loaded = self._open_from(path)
            if loaded:
                if self.overview_asked == asked:  # (what was picked is to be seen; asked for meanwhile, it stays)
                    self.close_overview()
                self.canvas.setFocus()  # (for Space, the arrows and the letters)
                remember_image(path)
                # (what differs from another image is no picture of the file)
                keep_picture(path, drawer(self.image_plot) if self.compared is None else None)
                self.show_status_message(self.with_range_note(
                    f"Loaded {os.path.basename(path.rstrip('/'))} in {time.time() - start_time:.2f} s"
                ))
                # The other images of its folder, to step through
                self._scan_directory_files()
                QTimer.singleShot(AHEAD_MS, self._look_ahead)
        if loaded is False:  # unreadable (None: the user cancelled)
            forget_image(path)
        if not loaded:
            self.timeline.look_beside(None)
            self._name_unopened(path)
        return loaded

    def _go_over_to(self, path):
        """The image at ``path`` is read, and takes the place of the one the
        tab shows: its name everywhere, and nothing kept of what was made of
        the one before. Its pixels and header follow at once (load_data)."""
        # What is marked stays where it is if the new image is in the other
        # sky frame, as the file of an image shown in Solar XY can be
        arriving = path if self._arriving is None else self._arriving.path
        view = self._view_left(arriving)
        self._marks_from = view and view._replace(another=path != self.source_path())
        self._reset_hpc_state()
        self.imagename, self._zoomed = path, None
        self.session_waiting = None
        self.end_passing()
        if self.page is not None:
            self.page.player.went_over(self)
        if self._arriving is not None:
            self._note_server_image(self._arriving)
        else:
            self._leave_server()
            self.dir_entry.setText(path)
        self.invalidate_contours()
        # Cleared, so that the view of the image before is not put back (a
        # step does that itself where the new image fits it: _step_view)
        clear_figure(self.figure)
        self.update_tab_name_from_path(path)

    def _leave_server(self):
        """The tab steps through a folder of this computer from here on."""
        self._server_image = None
        self._is_remote_mode = False
        self._remote_file_list = []
        self._remote_base_dir = None

    def _name_unopened(self, path):
        """``path`` did not open, and the tab is as it was: the path field
        names the image shown again. With none shown it keeps ``path``, for
        Enter to try once more (a file still being copied)."""
        if self.current_image_data is None:
            self.dir_entry.setText(path)
            if self.no_image is not None:  # (of a server's it names the copy as yet)
                self.no_image = self.no_image._replace(path=path)
            self._file_list, self._file_list_index = [], -1
            self._update_nav_buttons()
        else:
            self.dir_entry.restore()

    def _select_remote_file(self, main_window, begin="server", start=""):
        """Ask for what to open among the files of the server, or of this ``computer``
        in the folder ``start``."""
        self.browse_remote(
            main_window,
            lambda local_path, is_remote, folder: self.show_remote_image(
                main_window, local_path, is_remote, folder
            ),
            self, begin, start, self._open_chosen,
        )

    @staticmethod
    def browse_remote(main_window, on_image, parent=None, begin="server", start="", on_paths=None):
        """The window of Open… with the files of the server and those of this computer,
        which it ``begin``s with if that is "computer": ``on_image(local_path, is_remote,
        folder)`` with the image chosen, fetched if it is the server's; a dynamic spectrum
        goes to the Dynamic Spectrum Viewer. ``on_paths(paths)`` gets what is chosen of
        this computer, as from choose_to_open; without that it is one image."""
        try:
            from ..remote import RemoteFileBrowser

            browser = RemoteFileBrowser(
                main_window.remote_connection,
                cache=main_window.remote_cache,
                parent=parent or main_window,
                can_switch_server=True,
                begin=begin,
                start=start,
                folders=on_paths is not None,
            )
            browser.serverChanged.connect(main_window._on_remote_connected)

            def on_file_selected(local_path, is_remote):
                if on_paths is not None and not is_remote:
                    on_paths(browser.chosen)
                    return
                if not local_path or not os.path.exists(local_path):
                    return
                if fits_kind(local_path) == SPECTRUM:
                    main_window.open_spectrum(local_path)
                    return
                on_image(local_path, is_remote, browser.current_path)

            browser.fileSelected.connect(on_file_selected)
            browser.exec_()
            browser.deleteLater()
            main_window._show_connection_state()  # (it may have reconnected)

        except Exception:
            import traceback

            show_error(
                parent or main_window,
                "Could not open the files of the server",
                "The window could not be opened. Check the connection and try again.",
                traceback.format_exc(),
            )

    def show_remote_image(self, main_window, local_path, is_remote, folder):
        """Show ``local_path``, downloaded from the server's ``folder`` (or a
        local file picked in the remote browser, ``is_remote`` False), then
        step through that folder. Returns what on_visualization_changed
        does (True once shown)."""
        if not is_remote:
            return self.open_image_path(local_path)
        start_time = time.time()
        source = main_window.remote_cache.remote_source(local_path)
        path = source[1] if source else posixpath.join(folder, os.path.basename(local_path))
        image = ServerImage.of(main_window.remote_connection, path, local_path)
        # In a page, the image opens to the frame and view of the panes it
        # follows
        page = getattr(self, "page", None)
        with page.sync.joining(self) if page is not None else nullcontext(), waiting():  # (as for a local one)
            loaded = self._open_from(local_path, image)
            if loaded:
                self.close_overview()  # (it can show none of a server's)
                self.canvas.setFocus()
                self.show_status_message(self.with_range_note(
                    f"Loaded {posixpath.basename(path)} in {time.time() - start_time:.2f} s"
                ))
                # The folder's images named like it, as for a local image (and
                # not those of the folder stepped through before, till this
                # is listed)
                self._file_filter_pattern = _own_pattern(path)
                self._remote_file_list = []
                self._filter_server_images()
                self._populate_remote_file_list()
        if not loaded:
            self._name_unopened(image.place)
        return loaded

    def _shown_path(self):
        """The file the image shown was opened from, "" with none: not the
        temporary copy a Solar XY or K view of it is."""
        return (self.source_path() or "").rstrip("/")

    def _folder_name(self):
        """What to call the folder stepped through."""
        folder = self._remote_base_dir if self._is_remote_mode else self._file_base_dir
        folder = str(folder or "").rstrip("/")
        return os.path.basename(folder) or folder or "the folder"

    def open_server_place(self, place):
        """Open the image at ``place``, written as the path field shows one
        of the server connected to: "me@server:/data/a.fits". Returns whether
        it was so written (the status bar then says what came of it)."""
        main_window = self.window()
        connection = getattr(main_window, "remote_connection", None)
        if self._server_image is not None and place.startswith(f"{self._server_image.account}:/"):
            if self._server_connection() is None:
                self.show_status_message(self._why_away())
                return True
        if not connection or not place.startswith(f"{connection.connection_info}:/"):
            return False
        path = posixpath.normpath(place[len(connection.connection_info) + 1:])
        copy = self._load_remote_file(path, connection)
        if copy and fits_kind(copy) == SPECTRUM:
            main_window.open_spectrum(copy)
        elif copy:
            self.show_remote_image(main_window, copy, True, posixpath.dirname(path))
        return True

    def _note_server_image(self, image):
        """The tab shows the copy of ``image`` (a ServerImage): it steps
        through the folder on the server, and the path field says where the
        image is."""
        self._server_image = image
        self._is_remote_mode = True
        self._remote_base_dir = posixpath.dirname(image.path)

        field = self.dir_entry
        if field.text() != image.place:
            field.setText(image.place)
            usual = field.toolTip()

            def another():
                field.textChanged.disconnect(another)
                field.setToolTip(usual)

            field.setToolTip(as_typed(f"On the server. Its copy here is {image.copy}\n\n{usual}"))
            field.textChanged.connect(another)

    def copy_is_here(self, path=None):
        """Whether the file ``path``, the one shown unless given, is there to
        be read again. The copy of a server's image may be gone (the cache was
        cleared in another window): it is then fetched again, or the status
        bar says why not."""
        image = self._server_image
        path = path or self.imagename
        if image is None or path != image.copy or os.path.exists(path):
            return True
        return bool(self._load_remote_file(image.path))

    def _scan_directory_files(self, rescan_only=False):
        """List the images beside the one shown that match the filter
        pattern, to step through.

        Args:
            rescan_only: If True, don't change the filter pattern (user manually set it)
        """
        path = self._shown_path()
        if not path:
            return

        self._leave_server()

        # The folder holding the image (a CASA image is a folder itself)
        self._file_base_dir = os.path.dirname(path) or "."
        if not rescan_only:
            # What is named like the file just opened
            self._file_filter_pattern = _own_pattern(path)

        self._scanning_folder = True
        try:
            files = run_in_thread(
                self,
                f"Listing {self._folder_name()}…",
                _images_in_folder,
                self._file_base_dir,
                self._file_filter_pattern,
                {os.path.join(self._file_base_dir, os.path.basename(path))},  # (whatever it is called)
            )
        except Exception as e:
            if isinstance(e, Cancelled):
                self.show_status_message("Listing the folder cancelled")
            else:
                logger.error(f"Could not list {self._file_base_dir}: {e}")
                self.show_status_message(f"Could not list {self._folder_name()}: {getattr(e, 'strerror', None) or e}")
            files = []
        finally:
            self._scanning_folder = False

        self._take_file_list(files)
        if files and getattr(self, "_prefetch_after_scan", False):
            self._prefetch_after_scan = False
            self._prefetch_neighbour_files()

    def _take_file_list(self, files):
        """The folder holds ``files`` now. The image shown stays, at its
        place among them. Returns those that were not in the list before."""
        known = set(self._file_list)
        self._file_list = files
        self._file_list_index = (
            self.place_in_list(self._server_image.path) if self._is_remote_mode else self._place_of(self._shown_path())
        )
        self._update_nav_buttons()
        return [path for path in files if path not in known]

    def _place_of(self, path):
        """Where the local file ``path`` is in the file list, or -1."""
        if not path:
            return -1
        # (the list's paths are the folder's, however ``path`` is written)
        beside = os.path.join(self._file_base_dir or "", os.path.basename(path))
        if beside in self._file_list and os.path.abspath(beside) == os.path.abspath(path):
            return self._file_list.index(beside)
        full = os.path.abspath(path)
        return next((i for i, listed in enumerate(self._file_list) if os.path.abspath(listed) == full), -1)

    def _can_look_again(self):
        """Whether the files stepped through are a folder's of this
        computer, where more may have been written since it was listed."""
        return bool(self._file_base_dir) and not self._is_remote_mode and bool(self._shown_path())

    def _steps_look_again(self):
        """Whether a step past the last file looks at the folder again, for
        images written to it since: at a server's too, while it is connected."""
        return self._server_connection() is not None if self._is_remote_mode else self._can_look_again()

    def refresh_file_list(self, on_done=None):
        """Look at the folder again without waiting for it: images written
        to it since join the file list in their places, the one shown stays,
        and the strip counts them. ``on_done(added)``, if given, is
        then called with the paths that are new ([] if there are none, or
        the folder could not be read). Returns whether there is a folder to
        look at.

        Cheap enough to be asked every few seconds, by a timer or a file
        system watcher: only names not listed before are looked into, and
        there is one look at a time (asked again meanwhile, it looks once
        more after it). A file added may still be growing
        (``fits_io.still_being_written``, on a thread)."""
        if not self._can_look_again():
            return False
        waiting = [on_done] if on_done is not None else []
        look = self._folder_look
        if look is not None and (look.folder, look.pattern) == (self._file_base_dir, self._file_filter_pattern):
            look.next = (look.next or []) + waiting
            return True
        self._start_folder_look(waiting)
        return True

    def _start_folder_look(self, waiting):
        look = FolderLook(self._file_base_dir, self._file_filter_pattern, self._file_list, waiting)
        look.listed.connect(self._folder_looked_at)
        self._folder_look = look
        look.start()

    def _folder_looked_at(self, look, images):
        """The look at the folder has ended (refresh_file_list)."""
        if sip.isdeleted(self) or self.closed:
            return
        current = look is self._folder_look
        if current:
            self._folder_look = None
        added = []
        same = self._can_look_again() and (look.folder, look.pattern) == (
            self._file_base_dir, self._file_filter_pattern,
        )
        if same and images is not None and look.files is not self._file_list:
            # Listed anew meanwhile (a step at the end of the folder), and
            # perhaps after this look: this one may be the older
            look.next = look.waiting + (look.next or [])
            look.waiting = []
        elif same and images is not None and images != self._file_list:
            added = self._take_file_list(images)
        for tell in look.waiting:
            tell(added)
        if look.next is not None:
            if same and current and self._folder_look is None:
                self._start_folder_look(look.next)
            else:
                for tell in look.next:
                    tell([])

    def _look_again(self):
        """List the folder once more, waiting for it. Returns whether there
        are files that were not listed before. Raises Cancelled."""
        if self._is_remote_mode:
            return self._look_again_on_server()
        try:
            files = run_in_thread(
                self,
                f"Looking for newer files in {self._folder_name()}…",
                _images_in_folder,
                self._file_base_dir,
                self._file_filter_pattern,
                set(self._file_list),
            )
        except OSError as e:
            logger.warning(f"Could not list {self._file_base_dir}: {e}")
            return False
        return bool(self._take_file_list(files))

    def _look_again_on_server(self):
        """The same of the server's folder."""
        from ..remote.server_files import list_folder

        folder, known = self._remote_base_dir, set(self._file_list)
        try:
            entries = run_in_thread(
                self, f"Looking for newer files in {self._folder_name()}…",
                list_folder, self._server_connection(), folder,
            )
        except RuntimeError as e:
            logger.warning(f"Could not list {folder} on the server: {e}")
            return False
        if folder != self._remote_base_dir:
            return False
        self._populate_thread = None  # (a listing begun before is older)
        self._take_server_listing(entries)
        return not known.issuperset(self._file_list)

    def _prefetch_neighbour_files(self):
        """Start reading the files either side of the current one, and before
        them the planes either side in a cube, in the background, with the
        settings the next load will use."""
        from ..processing.prefetch import image_prefetcher

        if getattr(self, "_scanning_folder", False):
            self._prefetch_after_scan = True  # (of the folder it is listing)
            return
        index = getattr(self, "_file_list_index", -1)
        listed = index >= 0 and not getattr(self, "_is_remote_mode", False)
        # (a view turned to another frame holds the one plane)
        planes = range(len(self._plane_read[0]))
        near = [(self.imagename, at) for at in (self.plane + 1, self.plane - 1) if at in planes]
        if not self._known_beside(self.source_path()):
            near = []  # (a difference is only just asked for)
        if not listed and not near:
            return
        stokes = self.stokes_combo.currentText() if self.stokes_combo else "I"
        if stokes == "Lfrac":
            return  # its read writes a temporary image in the working directory
        try:
            threshold = float(self.threshold_entry.text())
        except (ValueError, AttributeError):
            return
        passed_over = self._unreadable or {}
        following = [self._places_ahead(kind) for kind in ("next", "prev")] if listed else ()
        neighbours = [
            next((self._file_list[place] for place in places if self._file_list[place] not in passed_over), None)
            for places in following
        ]
        image_prefetcher.schedule(
            [path for path in neighbours if path and self._known_beside(path)],
            stokes,
            threshold,
            tuple(self.current_rms_box),
            self._load_target_size(),
            self.sun_limit(),
            self.plane,
            self.plane_count,
            near,
            partial(self._against, ahead=True),
        )

    def _neighbours(self):
        """The places in the file list before and after the image on screen
        (-1 and the list's length where it has none). An image the list leaves
        out, by its pattern, is between the two its name would be between."""
        place = self.place_on_screen()
        if place >= 0:
            return place - 1, place + 1
        # (a server's files are listed whatever the case of their names)
        order = str.lower if self._is_remote_mode else str
        name = order(os.path.basename(self._shown_path()))
        after = sum(order(os.path.basename(path)) < name for path in self._file_list)
        return after - 1, after

    def _update_nav_buttons(self):
        """The buttons and the strip follow the file list and the place in it
        of the image shown."""
        if not hasattr(self, "_prev_file_btn"):
            return
        opened = bool(self._shown_path())
        now = f"those {how_chosen(self._file_filter_pattern)}".removeprefix("those named ")
        which = f"step through a part of the folder only, by their names (now {now})"
        for button, name, use in (
            (self._filter_btn, "Which files…", which),
            (self._playlist_btn, "Find an image… (Ctrl+F)", "by its time, its number, its frequency or a part of its name"),
        ):
            button.setEnabled(opened)
            button.setToolTip(f"{name}: {use}" if opened else f"{name}, once an image is open")
        self._refresh_overview_button()
        self.timeline.show_place()  # (and the buttons that step)
        self.content_changed.emit()
        self.show_time_page()

    def refresh_step_buttons(self):
        """The buttons that step, and the links to the first image, the last and
        the brightest, are as the place of the image on screen has it: all can be
        pressed while images play, in which that is another at every moment."""
        if not hasattr(self, "_prev_file_btn"):
            return
        # Which image is the first, and the last: on the strip, where that has an order of its own
        line = self.timeline
        own, plays = line.own_order, line.strip.playing
        at, count = (line.place_on_screen(), len(line.steps)) if own else (self.place_on_screen(), len(self._file_list))
        before, after = (at - 1, at + 1) if own else self._neighbours()
        planes = line.kind if line.along_planes else ""
        # Nothing to step to while the server of the images is not connected
        away = self._why_away() if self._is_remote_mode and not planes and self._server_connection() is None else ""
        looks = self._steps_look_again() and not planes  # ... at the end of the folder
        for button, name, keys, there, end in (
            (self._first_file_btn, "First", "{", count > 0 and at != 0, "first"),
            (self._prev_file_btn, "Previous", "[,", before >= 0, "first"),
            (self._next_file_btn, "Next", "].", after < count, "last"),
            (self._last_file_btn, "Last", "}", count > 0 and at != count - 1, "last"),
        ):
            there, name = there or plays, f"{name} {planes or 'image'}"
            more = looks and end == "last"  # (there may be images written since)
            button.setEnabled((there or more) and not away)
            button.setAccessibleName(name)
            key = keys[0] if not planes else keys[1:] if line.has_all_planes else ""  # (the first go through the files still)
            tip = f"{name} ({key})" if key else name
            if not there:
                tip += ", once an image is open" if not count else (
                    ": looks for files written after this one" if more else f": this is the {end} one"
                )
            button.setToolTip(away or tip)
        self.offer_highest()

    def _server_connection(self):
        """The window's connection if it is to the server whose images this
        tab steps through, else None."""
        connection = getattr(self.window(), "remote_connection", None)
        if not connection or not connection.is_connected():
            return None
        if self._server_image is not None:
            from ..remote.file_cache import server_name

            if server_name(connection) != self._server_image.server:
                return None  # (the same path there is another file)
        return connection

    def _why_away(self):
        """Why this tab's images on a server cannot be stepped through now."""
        connection = getattr(self.window(), "remote_connection", None)
        if self._server_image is None:
            return "Not connected to the server"
        account = self._server_image.account
        if connection and connection.is_connected():
            return f"These images are on {account}, not on the server connected to now"
        return f"Not connected to {account}, where these images are"

    def follow_server(self):
        """The window's connection has changed: a server's images can be
        stepped through only while it is there, and a folder that could not
        be listed is listed once it is back."""
        if self._is_remote_mode and self._folder_unlisted and self._server_connection() is not None:
            self._populate_remote_file_list()
        else:
            self._update_nav_buttons()

    def copy_is_current(self):
        """Before the image shown is read again: one on a server is looked at
        there, and fetched again if it has changed. Whether there is something
        to read (if not, the status bar says why)."""
        if self._server_image is None or self._server_connection() is None:
            return self.copy_is_here(self.source_path())
        return bool(self._load_remote_file(self._server_image.path))

    def _populate_remote_file_list(self, on_done=None):
        """List the server's folder the tab steps through, in a thread.
        ``on_done()``, if given, is called when that has ended, however it
        went."""
        connection, folder = self._server_connection(), self._remote_base_dir
        self._folder_unlisted = connection is None
        self._update_nav_buttons()
        if connection is None:
            if on_done is not None:
                QTimer.singleShot(0, on_done)
            return
        from ..remote.server_files import ListDirectoryThread, base_finished, listed_lately

        # (the listing the image was just chosen from will do)
        listed = listed_lately(connection, folder)
        if listed is not None:
            self._populate_thread = None
            self._take_server_listing(listed)
            if on_done is not None:
                QTimer.singleShot(0, on_done)
            return

        thread = ListDirectoryThread(connection, folder)
        self._populate_thread = thread

        def current():
            """Whether this is the newest listing (an older one may end
            after it), of the folder the tab still steps through, if it is
            not closed."""
            return not sip.isdeleted(self) and thread is self._populate_thread and self._remote_base_dir == folder

        def on_listed(entries):
            if current():
                self._take_server_listing(entries)

        def on_error(reason):
            if current():
                logger.warning(f"Failed to list {folder} on the server: {reason}")
                self._folder_unlisted = True
                self._take_server_listing([])
                self.show_status_message(f"Could not list {folder}: {reason}")

        thread.finished.connect(on_listed)
        thread.error.connect(on_error)
        FileNavigationMixin._remote_listings.add(thread)
        ended = base_finished(thread)
        ended.connect(begin_activity(f"Listing {folder}…", self, blocking=False).finish)
        ended.connect(lambda: FileNavigationMixin._remote_listings.discard(thread))
        if on_done is not None:
            ended.connect(on_done)
        thread.start()

    def _take_server_listing(self, entries):
        """Step through the images among the ``entries`` of the server's
        folder, FITS or CASA."""
        self._remote_file_list = images_listed(entries)
        self._filter_server_images()
        self._update_nav_buttons()

    def _filter_server_images(self):
        """The file list: the images of the server's folder that match the
        filter, and which of them is shown."""
        shown = self._server_image.path if self._server_image is not None else None
        passes = lets_through(self._file_filter_pattern)
        self._file_list = [e.path for e in self._remote_file_list if passes(e.name)]
        self._file_list_index = self._file_list.index(shown) if shown in self._file_list else -1

    def _load_remote_file(self, remote_path, connection=None):
        """The path of the copy here of the file ``remote_path`` of the server
        whose images the tab steps through (or of ``connection``), fetched
        unless it is up to date; None if the user cancelled, False if it
        could not be fetched (the status bar says why)."""
        connection = connection or self._server_connection()
        if connection is None:
            self.show_status_message(self._why_away())
            return False
        # The download's dialog leaves the file list's window usable
        if getattr(self, "_loading_remote", False):
            self.show_status_message("Still loading the last image")
            return False
        self._loading_remote = True
        try:
            return self._fetch_remote_file(remote_path, connection)
        except (InterruptedError, Cancelled) as e:
            self.show_status_message(str(e) or "Cancelled")
            return None
        except Exception as e:
            logger.warning(f"Failed to load {remote_path} from the server: {e}")
            self.show_status_message(f"Could not load {os.path.basename(remote_path)}: {e}")
            return False
        finally:
            self._loading_remote = False

    def _fetch_remote_file(self, remote_path, connection):
        """As _load_remote_file, but what goes wrong is raised (Cancelled or
        InterruptedError: the user stopped it)."""
        from ..remote.download_thread import DownloadThread, look_up
        from ..remote.transfer import wait_for_download

        cache = self.window().remote_cache
        self._await_ending_download()
        # (on a thread: with the window held up here, the health check could
        # not notice a dead connection)
        name = os.path.basename(remote_path)
        info, copy = run_in_thread(
            self, f"Checking {name} on the server…", look_up, connection, cache, remote_path
        )
        if info.is_dir and info.table_type == "":
            raise RuntimeError("it is a folder, not a CASA image")
        if copy:
            return copy
        thread = DownloadThread(connection, cache, remote_path, info)
        try:
            return wait_for_download(self, thread)
        except InterruptedError:
            FileNavigationMixin._ending_download = thread
            raise

    def _await_ending_download(self):
        """Wait for the download stopped last, if it runs yet: it replaces
        the shared SFTP channel when it stops, under any transfer started
        before that, and it writes to the same cached file. Cancelling this
        wait raises Cancelled."""
        from ..remote.download_thread import TRANSFER_STALL_TIMEOUT

        thread = FileNavigationMixin._ending_download
        if thread is None or thread.isFinished():
            return
        # (A stalled link ends it at its timeout, then a reconnect)
        limit_ms = (TRANSFER_STALL_TIMEOUT + 60) * 1000
        if not run_in_thread(self, "Stopping what was fetched before…", thread.wait, limit_ms):
            raise RuntimeError("what was fetched before has not stopped yet: try again in a moment")

    def _load_file_index(self, new_index, done="Loaded", kind=None, stepping=False, display=None, view=None):
        """Load file ``new_index`` of the file list (as next/previous do);
        once it is shown, the status bar says ``done`` and its name. A
        dynamic spectrum in the list goes to the Dynamic Spectrum Viewer and
        the tab keeps its image. ``kind``: what the file holds (fits_kind),
        where that has been read. ``stepping``: a dynamic spectrum, or a
        server's file that would not open before, is left alone, and
        PASSED_OVER returned. ``display``: the one it is kept in, lock or
        none (a _shown_display). ``view``: the (sky frame, unit) it is converted
        to, as converted_to gives them; None: those of the image before, or, if
        that could not be converted, those that it was to be shown in."""
        listed_path = new_path = self._file_list[new_index]
        server_image = None
        if self._is_remote_mode:
            connection = self._server_connection()
            new_path = self._load_remote_file(listed_path)
            if not new_path:
                return new_path  # the image stays
            if stepping and self._would_not_open(listed_path, new_path):
                return PASSED_OVER
            server_image = ServerImage.of(connection, listed_path, new_path)
            # (the list may have changed under the download)
            new_index = self._file_list.index(listed_path) if listed_path in self._file_list else -1
        try:
            kind = kind or run_in_thread(self, self.load_label(new_path), fits_kind, new_path)
        except Cancelled:
            self.show_status_message(f"Loading {os.path.basename(new_path)} cancelled")
            return None
        if kind == SPECTRUM:
            if stepping:
                return PASSED_OVER
            main_window = self.window()
            if hasattr(main_window, "open_spectrum"):
                return main_window.open_spectrum(new_path)
            return False
        before = (self._file_list_index, self.imagename)
        self._file_list_index = new_index

        # What the step keeps of how the image is looked at: the view (zoom
        # and pan, and with it where the regions and annotations lie), the
        # sky frame and unit it was converted to, and with the range lock
        # on the display (read here: a converted image is loaded twice, as
        # the file is and then converted)
        due = self._view_due
        frame, unit = view or (due[1:] if due and due[0] == self.imagename else self.converted_to())
        self._step_view = self._view_left(listed_path, turned=frame is not None)
        self._step_display = display or self.display_to_hold(listed_path)
        self._step_rule = self.range_rule, self.range_by_hand
        self._step_given = self._view_kind()[1], self.given_in_unit()
        # The file as it is stays unseen when a converted view follows it
        held = (frame or unit) and self.canvas.updatesEnabled()
        if held:
            self.canvas.setUpdatesEnabled(False)
        self.composite_waits = bool(frame or unit)
        # Till it is converted the pane has the file as it is, with the marks of
        # the image before: a session of what is open is of that one still
        window = self.window()
        if (frame or unit) and hasattr(window, "_pane_state"):
            self.state_before = window._pane_state(self, Files())
        try:
            shown = self._open_from(new_path, server_image, keep_plane=True)
            self.composite_waits = False
            if frame is not None and not self._passing_image:
                # (the image before is in its own frame, too: the view and what is marked go on from this one)
                self._step_view = None
            converted = not shown or self.show_view(frame, unit, quiet=True)
            if shown:
                self._view_due = (self.imagename, frame, unit) if converted is False else None
            if not shown and self.imagename == before[1]:
                self._file_list_index = before[0]  # the image stayed
            self._note_readable(listed_path, shown, new_path)
            if server_image is None and self._file_list[new_index : new_index + 1] != [new_path]:
                # (the folder was looked at meanwhile: other places)
                self._file_list_index = self._place_of(new_path if shown else self._shown_path())
        finally:
            self.composite_waits, self.state_before = False, None
            view, self._step_view = self._step_view, None
            self._step_display = self._step_given = None
            self._marks_carried = None
            # (still on the file as it is: its conversion did not come)
            unconverted, self._passing_image = self._passing_image, False
            if held:
                self.canvas.setUpdatesEnabled(True)
                self.canvas.update()

        if unconverted and shown:
            self._settle_marks(view)
        self.settle_composite()
        self._update_nav_buttons()
        if shown and converted:  # (else it says why not)
            self.show_status_message(self.with_range_note(f"{done} {os.path.basename(new_path)}"))
        return shown

    def go_to_file(self, path, view=None):
        """The image ``path`` in the place of the one shown, as a step goes to
        one (in its view, sky frame and unit, or converted to ``view``: see
        _load_file_index), from any folder: that is the one stepped through from
        then on. On the server it is one of that. Returns what _load_file_index
        does."""
        place = self.place_in_list(path) if self._is_remote_mode else self._place_of(path)
        if place >= 0:
            return self._load_file_index(place, view=view)
        base, pattern, listed = self._file_base_dir, self._file_filter_pattern, self._file_list
        goes_along = self._filter_for(path)
        if self._is_remote_mode:
            files = [path]
        else:
            folder = os.path.dirname(path)
            try:
                files = run_in_thread(
                    self, f"Listing {os.path.basename(folder)}…", _images_in_folder, folder, goes_along, {path}
                )
            except (Cancelled, OSError) as e:
                why = "cancelled" if isinstance(e, Cancelled) else f"could not be listed: {e.strerror or e}"
                self.show_status_message(f"{os.path.basename(folder)} {why}")
                return None
            self._file_base_dir = folder
        self._file_filter_pattern = goes_along
        self._take_file_list(files)
        shown = self._load_file_index(files.index(path), view=view) if path in files else False
        if not shown:
            self._file_base_dir, self._file_filter_pattern = base, pattern
            self._take_file_list(listed)
        elif self._is_remote_mode:
            self._remote_file_list = []
            self._filter_server_images()
            self._populate_remote_file_list()
        return shown

    def _filter_for(self, path):
        """The file filter in the folder of the image ``path``: the one there
        is, or where it does not let that image through (by a frequency in the
        names, say), that of the files named like it."""
        kept = self._file_filter_pattern
        return kept if lets_through(kept)(os.path.basename(path)) else _own_pattern(path)

    def _open_from(self, path, server_image=None, keep_plane=False):
        """Show the image at ``path``, the copy of ``server_image`` if it is
        one of a server's, in the place of the one shown; returns what
        on_visualization_changed does. A cube opens at its first plane, or
        with ``keep_plane``, as in a step, at that of the one shown, if it has
        as many (or at the one a session asks for). And the rule chosen for the
        range holds in a step alone."""
        self._arriving, chosen, shown = server_image, self.range_chosen, None
        if not keep_plane:
            self.range_chosen = None
            if self._plane_asked is None:
                self._plane_asked = 0, 1
        try:
            shown = self.on_visualization_changed(dir_load=True, path=path)
        finally:
            self._arriving = self._plane_asked = None
            if not shown:
                self.range_chosen = chosen
        return shown

    def _note_readable(self, listed_path, shown, path):
        """The file ``listed_path`` of the file list, at ``path`` here, opened
        (``shown``) or would not (False): steps pass over it from now on,
        until it changes."""
        if self._unreadable is None:
            self._unreadable = {}
        if shown:
            self._unreadable.pop(listed_path, None)
        elif shown is False:
            try:
                self._unreadable[listed_path] = run_in_thread(
                    self, self.load_label(path), file_signature, path
                )
            except Cancelled:
                pass  # (it is tried again)

    def _would_not_open(self, listed_path, copy):
        """Whether the server's file ``listed_path``, as it is in ``copy``,
        has been tried and would not open."""
        tried = (self._unreadable or {}).get(listed_path)
        return tried is not None and tried == file_signature(copy)

    def is_passed_over(self, path):
        """Whether the image ``path``, of the folder on screen or one beside it,
        has been tried, would not open, and is the same as it was then."""
        if path not in (self._unreadable or {}):
            return False
        copy = self.window().remote_cache.copy_of(self._server_image.server, path) if self._is_remote_mode else path
        return copy is not None and self._would_not_open(path, copy)

    def _say_of_step(self, message):
        """The status bar says ``message`` of a step, unless the pane only
        follows another one's."""
        page = getattr(self, "page", None)
        if page is None or not page.sync._busy:
            self.show_status_message(message)

    def _image_to_go_to(self, kind):
        """The path of the image a step (``kind``: "prev", "next", "first" or
        "last") goes to, or None, the status bar saying why. A step forward
        that finds nothing looks at the folder again, for images written to
        it since; one to the last file always does. Raises Cancelled."""
        forward = kind in ("next", "last")
        may_look = forward and self._steps_look_again()
        if kind == "last" and may_look:
            self._look_again()
            may_look = False
        path, unfinished = self._first_image(kind)
        if path is None and may_look and self._look_again():
            path, unfinished = self._first_image(kind)
        if path is not None:
            return path
        self._say_no_image(kind, unfinished)
        return None

    def _say_no_image(self, kind, unfinished=""):
        """The status bar says why a step finds no image to go to
        (``unfinished``: a file on its way that is still being written)."""
        forward = kind in ("next", "last")
        folder = self._folder_name()
        if unfinished:
            why = f"{os.path.basename(unfinished)} is still being written"
        elif self._places_ahead(kind):
            why = (
                f"No image {'after' if forward else 'before'} this one in {folder}: only "
                "dynamic spectra, or files that could not be read"
            )
        elif forward and self._steps_look_again():
            why = f"No newer file in {folder}"
        elif self.steps_in_time() or self.timeline.own_order:
            from ..processing.composite_rules import frequency_text

            mhz = self.image_frequency()
            of = f"at {frequency_text(1e6 * mhz)}" if mhz else f"of {self.own_name()}"
            why = f"This is the {'last' if forward else 'first'} image {of} in {folder}"
        elif self._file_list:
            why = f"This is the {'last' if forward else 'first'} file in {folder}"
        else:
            return
        self._say_of_step(why)

    def _places_ahead(self, kind):
        """The places in the file list a step looks for an image at, in its
        order: from the image's neighbour or the list's end, short of the
        image itself. The strip can have an order of its own (by the time, of
        the images at one frequency): that is theirs then."""
        line = self.timeline
        if line.own_order and not line.along_planes and line.place_on_screen() >= 0:
            steps, at = line.steps, line.place_on_screen()
            ahead = {"prev": steps[:at][::-1], "next": steps[at + 1 :], "first": steps[:at], "last": steps[:at:-1]}
            return [self.place_in_list(step) for step in ahead[kind]]
        before, after = self._neighbours()
        total = len(self._file_list)
        shown = self.place_on_screen()
        places = {
            "prev": range(before, -1, -1),
            "next": range(after, total),
            "first": range(total),
            "last": range(total - 1, -1, -1),
        }[kind]
        if shown in places:
            places = places[: places.index(shown)]
        if self.steps_in_time():
            places = [place for place in places if self.is_in_time(self._file_list[place])]
        return places

    def _first_image(self, kind):
        """What _image_to_step_to finds for this step, as (its path or None,
        the path of one still being written or ""). A server's files are not
        looked into. Raises Cancelled."""
        paths = [self._file_list[place] for place in self._places_ahead(kind)]
        if not paths or self._is_remote_mode:
            return paths[0] if paths else None, ""
        found, unfinished = run_in_thread(
            self, self.load_label(paths[0]), _image_to_step_to, paths, dict(self._unreadable or {})
        )
        return paths[found] if found is not None else None, unfinished

    def _step_and_tell(self, kind, done="Loaded"):
        """Go to the previous, next, first or last image of the file list,
        and the panes following this one go too unless the user cancelled.
        Returns whether it is shown: False also when there was no image to go
        to, so None always means cancelled."""
        try:
            path = self._image_to_go_to(kind)
        except Cancelled:
            self.show_status_message("Cancelled")
            return None
        if path is None or path not in self._file_list:
            return False
        # (the panes that step with this one take its range once they
        # have: compare_sync's stepping and frame_stepped)
        page = getattr(self, "page", None)
        with page.sync.stepping(self) if page is not None else nullcontext():
            if self._is_remote_mode:
                shown = self._step_on_server(kind, done)
            else:
                shown = self._load_file_index(self._file_list.index(path), done, IMAGE)
        if shown is not None:
            self._stepped(kind)
        return shown

    def _step_on_server(self, kind, done):
        """Load the first image a step (``kind``) comes to in the server's
        folder, as _load_file_index. What a file there holds is known only
        once it is fetched, unless its name and its header say it is a
        dynamic spectrum: those are passed over unfetched."""
        for path in [self._file_list[place] for place in self._places_ahead(kind)]:
            spectrum = self._spectrum_on_server(path)
            if spectrum is None:
                return None  # cancelled
            if spectrum or path not in self._file_list:
                continue
            shown = self._load_file_index(self._file_list.index(path), done, stepping=True)
            if shown is not PASSED_OVER:
                return shown
        self._say_no_image(kind)
        return False

    def _spectrum_on_server(self, path):
        """Whether the server's file ``path`` is known to hold a dynamic
        spectrum: from its copy here, else, if it is named as one, from its
        header (it can be large, and is only stepped over). None if the user
        cancelled reading that."""
        from ..remote.browser_parts import header_kind, kind_of
        from ..remote.server_files import header_text

        connection = self._server_connection()
        if connection is None:
            return False  # (loading it says so)
        copy = self.window().remote_cache.copy_of(self._server_image.server, path)
        if copy is not None:
            return fits_kind(copy) == SPECTRUM
        entry = next((e for e in self._remote_file_list if e.path == path), None)
        if entry is None or kind_of(entry) != SPECTRUM:
            return False
        try:
            text = run_in_thread(
                self, f"Checking {entry.name} on the server…", header_text, path, connection
            )
            return header_kind(text) == SPECTRUM
        except Cancelled:
            self.show_status_message("Cancelled")
            return None
        except Exception as e:
            logger.warning(f"Header of {path} on the server not read: {e}")
            return False  # (fetching it says what is wrong)

    def step_by_key(self, kind, through="file"):
        """One of the keys [ ] { }: a step ("prev", "next", "first" or
        "last"), or of , and . ``through`` the planes of a cube ("plane"),
        unless it came in behind the last one."""
        if self._came_behind():
            return False
        return self._step_at_once(kind, through) or self.step_when_ready(getattr(self, f"_on_{kind}_{through}"))

    def _came_behind(self):
        """Whether a key's step came in behind the last one: the repeats of a
        held key wait out a slow image, and would go on stepping long after it
        is let go."""
        return self._step_settling or time.monotonic() - self._last_step_end < STEP_BEHIND_S

    def step_when_ready(self, step):
        """Take the ``step``, a function that waits for its image, unless its key
        came in behind the last one. Returns what it does, or False."""
        if self._came_behind():
            return False
        try:
            return step()
        finally:
            # (a timer of 0 ms fires once the input waiting has been handled)
            self._step_settling = True
            QTimer.singleShot(0, self._step_settled)

    def step_by_button(self, kind, through="file"):
        """One of the buttons beside the position in the list, or beside the
        plane's name (``through`` "plane"): "prev" or "next"."""
        return self._step_at_once(kind, through) or getattr(self, f"_on_{kind}_{through}")()

    def _step_at_once(self, kind, through):
        """Take a step by a picture of the image it comes to, if that is
        there already: it is on screen at once, and the image follows when
        the steps rest (core/playback.py). Whether it was."""
        return self.page is not None and self.page.player.step(self, kind, through)

    def _step_settled(self):
        self._step_settling = False
        self._last_step_end = time.monotonic()

    def _on_prev_file(self):
        """Load the previous file in the file list"""
        return self._step_and_tell("prev")

    def _on_next_file(self):
        """Load the next file in the file list"""
        return self._step_and_tell("next")

    def _on_first_file(self):
        """Load the first file in the file list"""
        return self._step_and_tell("first", "Loaded first file:")

    def _on_last_file(self):
        """Load the last file in the file list"""
        return self._step_and_tell("last", "Loaded last file:")

    def find_image(self):
        """The card over the strip in which one of the images gone through is
        found (dialogs/find_image.py)."""
        self._open_finder()

    def which_files(self):
        """Its other side, which says which files of the folder those are."""
        self._open_finder(files=True)

    def _open_finder(self, files=False):
        from ..dialogs.find_image import FindImageCard

        if self._finder is None:
            self._finder = FindImageCard(self)
        self._finder.open_over(self.timeline.strip.place_button, files)

    def list_folder_names(self, on_done):
        """``on_done(names)`` with the names of all the images of the folder
        stepped through, whatever the filter: at once for a server's (listed
        when one was opened), else when a thread has listed it."""
        if self._is_remote_mode:
            on_done([entry.name for entry in self._remote_file_list])
            return
        look = FolderLook(self._file_base_dir or ".", "*", self._file_list, [])
        look.listed.connect(
            lambda _look, images: on_done([os.path.basename(path) for path in images or ()])
        )
        look.start()

    @property
    def file_filter(self):
        """The glob that the names of the files gone through have."""
        return self._file_filter_pattern

    def files_chosen(self):
        """That glob, where it asks for more than the kind of file: "" while the
        images are all those named like the one opened."""
        return "" if KIND_ALONE.fullmatch(self._file_filter_pattern) else self._file_filter_pattern

    def set_file_filter(self, pattern):
        """Step through the files matching the glob ``pattern`` (all of them
        with none)."""
        self._file_filter_pattern = pattern or "*"
        if self._is_remote_mode:
            self._filter_server_images()
            self._update_nav_buttons()
        else:
            self._scan_directory_files(rescan_only=True)

        found = len(self._file_list)
        if OR in self._file_filter_pattern:
            self.show_status_message(f"The strip, its keys and Play go through these {found:,} images alone")
            return
        self.show_status_message(
            f"{f'{found:,}' if found else 'No'} file{'' if found == 1 else 's'} in {self._folder_name()} "
            f"match{'es' if found == 1 else ''} {self._file_filter_pattern}"
        )

    def open_in_folder(self, folder, images, index):
        """Go over to ``images[index]``, and step through its ``folder`` from
        then on: the display is kept as from one image to the next. Where it
        does not open, the image before stays, with its folder and filter."""
        pattern = self._file_filter_pattern
        self._file_list, self._file_list_index = list(images), -1  # (till one of them shows)
        self._file_filter_pattern = self._filter_for(images[index])
        if not self._is_remote_mode:
            self._file_base_dir = folder
        if not self._load_file_index(index):
            self._file_filter_pattern = pattern
        # The pane's own listing (by its filter) of the folder of the image it
        # shows now
        if self._is_remote_mode:
            self._remote_base_dir = posixpath.dirname(self._server_image.path)
            self._populate_remote_file_list()
        else:
            self._scan_directory_files(rescan_only=True)

    def open_listed(self, path):
        """Open ``path``, one of the file list, picked by the user. Returns
        whether it is shown (None if the user cancelled)."""
        if path not in self._file_list:
            self.show_status_message(f"{os.path.basename(path)} is no longer in the list")
            return False
        page = getattr(self, "page", None)
        if page is not None:  # (the pane may not be the one in front)
            page.set_active_pane(self)
            self.window().tab_widget.setCurrentWidget(page)
        return self._load_file_index(self._file_list.index(path))
