"""
Opening files and stepping through a folder (of this computer or a server).
"""

import logging
from contextlib import nullcontext
import os
import threading
import time

from PyQt5 import sip
from PyQt5.QtCore import QObject, Qt, QTimer, pyqtSignal

from ..processing.fits_io import (
    IMAGE,
    SPECTRUM,
    casa_table_type,
    fits_kind,
    is_casa_image,
    named_as_fits,
    still_being_written,
)
from ..processing.image_meta import file_signature
from ..ui.activity import track_thread
from ..ui.background import Cancelled, run_in_thread
from ..ui.errors import show_error
from ..ui.open_image import choose_image
from ..ui.recent_files import forget_image, last_image_folder, remember_image

logger = logging.getLogger(__name__)

# A server silent for this long (s) while listing a folder is given up on
LISTING_TIMEOUT = 60
# A key's step this soon after the last one ended (s) came in behind it
STEP_BEHIND_S = 0.015


def _own_pattern(path):
    """The glob of what is named like ``path``: by its extension, as written
    (.FITS, .fit, .fits.gz, .im), or anything if it has none."""
    stem, extension = os.path.splitext(os.path.basename(path))
    if extension.lower() in (".gz", ".fz"):
        extension = os.path.splitext(stem)[1] + extension
    return f"*{extension}"


def _images_in_folder(folder, pattern, known=()):
    """The FITS files and CASA images in ``folder`` matching the glob
    ``pattern``, sorted. On a thread: a network disk can take its time.
    ``known`` are images found in it before, taken as such again."""
    import fnmatch

    images = []
    with os.scandir(folder) as entries:
        for entry in entries:
            if not fnmatch.fnmatch(entry.name, pattern):
                continue
            # (which are folders comes with the listing: nothing more is
            # asked of the disk for a file, nor for an image known)
            if entry.path in known or (
                is_casa_image(entry.path) if entry.is_dir() else named_as_fits(entry.name)
            ):
                images.append(entry.path)
    return sorted(images)


# What opens the CASA tables that hold no image, by their type
_TABLE_USE = {
    "Measurement Set": "a Measurement Set, not an image. Apps > Create dynamic spectra… "
    "makes a dynamic spectrum of it.",
    "Calibration": "a calibration table, not an image. Apps > Calibration table visualizer "
    "shows it.",
}


def what_to_open(path):
    """What opening the local ``path`` means, as (kind, path): IMAGE or
    SPECTRUM, and the file to open, which for a folder is the first image in
    it (the first dynamic spectrum where it holds no image). Or (None, why
    there is nothing to open, for the user). Reads folders and headers, so
    on a thread."""
    name = os.path.basename(path.rstrip("/")) or path
    if not os.path.exists(path):
        return None, f"{path} does not exist."
    if not os.path.isdir(path) or is_casa_image(path):
        return (SPECTRUM if fits_kind(path) == SPECTRUM else IMAGE), path
    table = casa_table_type(path)
    if table:
        return None, f"{name} is {_TABLE_USE.get(table, 'a CASA table, not an image.')}"
    try:
        images = _images_in_folder(path, "*")
        with os.scandir(path) as entries:
            folders = any(entry.is_dir() for entry in entries)
    except OSError as e:
        return None, f"The folder {name} could not be read: {e.strerror or e}."
    for image in images:
        if fits_kind(image) != SPECTRUM:
            return IMAGE, image
    if images:
        return SPECTRUM, images[0]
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


class FileNavigationMixin:
    """File selection, directory scanning, prev/next/first/last, filter and playlist.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``contour_layers``, ``current_image_data``, ``dir_entry``, ``figure``,
    ``_file_pos_label``, ``_first_file_btn``, ``imagename``,
    ``_last_file_btn``, ``_next_file_btn``, ``load_label``,
    ``on_visualization_changed``, ``_open_dialogs``, ``page``,
    ``_prev_file_btn``, ``_load_target_size``, ``_reset_hpc_state``,
    ``show_status_message``, ``stokes_combo``, ``threshold_entry``,
    ``update_tab_name_from_path``, ``window``, ``with_range_note``
    """

    # Remote folder listings still running (one replaced by a newer listing
    # runs on to its end), kept from the garbage collector until they end:
    # a QThread dropped while it runs aborts the app
    _remote_listings: set = set()
    # The download cancelled last, which stops only at its next data, so
    # kept likewise (see _await_ending_download)
    _ending_download = None
    _last_step_end = 0.0  # when the last step ended
    _step_settling = False  # ...with the keys pressed during it yet to come
    _folder_look = None  # the FolderLook under way (refresh_file_list)
    _unreadable = None  # path: file_signature of files steps pass over
    _file_list_window = None  # the File list window, while open

    def _stepped(self, kind):
        """The page hears of a step ("prev", "next", "first", "last"): the
        panes following this one step too (core/compare_sync.py). The
        keys [ ] { } are the page's, for its active pane."""
        page = getattr(self, "page", None)
        if page is not None:
            page.sync.frame_stepped(self, kind)

    def select_file_or_directory(self):
        # Check if we're in remote mode - if so, use remote file browser
        main_window = self.window()
        if hasattr(main_window, "remote_connection") and main_window.remote_connection:
            if main_window.remote_connection.is_connected():
                # Use remote file browser instead of local dialog
                self._select_remote_file(main_window)
                return

        # The current image's folder, else that of the last image opened
        start_dir = last_image_folder()
        if self.imagename and not self._is_remote_mode:
            start_dir = os.path.dirname(self.imagename.rstrip("/"))
        path = choose_image(self, directory=start_dir)
        if path:
            self.open_path(path)

    def open_path(self, path):
        """Open ``path`` where it belongs: an image in this tab, a dynamic
        spectrum in the Dynamic Spectrum Viewer (see the window's
        ``open_path``)."""
        main_window = self.window()
        if hasattr(main_window, "open_path"):
            return main_window.open_path(path, tab=self)
        return self.open_image_path(path)

    def open_image_path(self, path):
        """Show the local image ``path`` (a FITS file or CASA image) in this
        tab. Returns whether it loaded (None if the user cancelled); if so it
        goes first in Open Recent."""
        import time

        start_time = time.time()
        # In a page, the image opens to the frame and view of the panes it
        # follows (once its folder is scanned: a conversion renames it)
        page = getattr(self, "page", None)
        with page.sync.joining(self) if page is not None else nullcontext():
            loaded = self.on_visualization_changed(dir_load=True, path=path)
            if loaded:
                self._is_remote_mode = False
                self._remote_file_list = []
                self._remote_base_dir = None
                remember_image(path)
                self.show_status_message(self.with_range_note(
                    f"Loaded {os.path.basename(path.rstrip('/'))} in {time.time() - start_time:.2f} s"
                ))
                # The other images of its folder, to step through
                self._scan_directory_files()
        if loaded is False:  # unreadable (None: the user cancelled)
            forget_image(path)
        if not loaded:
            self._name_unopened(path)
        return loaded

    def _go_over_to(self, path):
        """The image at ``path`` is read, and takes the place of the one the
        tab shows: its name everywhere, and nothing kept of what was made of
        the one before. Its pixels and header follow at once (load_data)."""
        self._reset_hpc_state()
        self.imagename = path
        self.dir_entry.setText(path)
        self.invalidate_contours()
        # Cleared, so that the view of the image before is not put back (a
        # step does that itself where the new image fits it: _step_view)
        self.figure.clear()
        self.update_tab_name_from_path(path)

    def _name_unopened(self, path):
        """``path`` did not open, and the tab is as it was: the path field
        names the image shown again. With none shown it keeps ``path``, for
        Enter to try once more (a file still being copied)."""
        if self.current_image_data is None:
            self.dir_entry.setText(path)
            self._file_list, self._file_list_index = [], -1
            self._update_nav_buttons()
        else:
            self.dir_entry.restore()

    def _select_remote_file(self, main_window):
        """
        Open the remote file browser when in remote mode.
        This is called by select_file_or_directory when connected to a remote server.
        """
        self.browse_remote(
            main_window,
            lambda local_path, is_remote, folder: self.show_remote_image(
                main_window, local_path, is_remote, folder
            ),
            parent=self,
        )

    @staticmethod
    def browse_remote(main_window, on_image, parent=None):
        """The remote file browser: ``on_image(local_path, is_remote,
        folder)`` with the image chosen (downloaded); a dynamic spectrum goes
        to the Dynamic Spectrum Viewer."""
        try:
            from ..remote import RemoteFileBrowser

            # Either kind of image: a FITS file or a CASA image folder
            browser = RemoteFileBrowser(
                main_window.remote_connection,
                cache=main_window.remote_cache,
                parent=parent or main_window,
                casa_mode=None,
                can_switch_server=hasattr(main_window, "_on_remote_server_changed"),
            )
            if hasattr(main_window, "_on_remote_server_changed"):
                browser.serverChanged.connect(main_window._on_remote_server_changed)

            def on_file_selected(local_path, is_remote):
                if not local_path or not os.path.exists(local_path):
                    return
                if fits_kind(local_path) == SPECTRUM:
                    main_window.open_spectrum(local_path)
                    return
                on_image(local_path, is_remote, browser.current_path)

            browser.fileSelected.connect(on_file_selected)
            browser.exec_()
            # (it may have reconnected)
            for update in ("_update_remote_menu_state", "_update_remote_status_indicator"):
                if hasattr(main_window, update):
                    getattr(main_window, update)()

        except Exception:
            import traceback

            show_error(
                parent or main_window,
                "Could not open the remote browser",
                "The window could not be opened. Check the connection and try again.",
                traceback.format_exc(),
            )

    def show_remote_image(self, main_window, local_path, is_remote, folder):
        """Show ``local_path``, downloaded from the server's ``folder`` (or a
        local file picked in the remote browser, ``is_remote`` False), then
        step through that folder. Returns what on_visualization_changed
        does (True once shown)."""
        import time

        start_time = time.time()
        self._reset_hpc_state()
        self.imagename = local_path
        self.dir_entry.setText(local_path)
        self.invalidate_contours()
        self.figure.clear()
        # In a page, the image opens to the frame and view of the panes it
        # follows
        page = getattr(self, "page", None)
        with page.sync.joining(self) if page is not None else nullcontext():
            loaded = self.on_visualization_changed(dir_load=True)
            self.update_tab_name_from_path(local_path)

        # Set mode based on what was selected
        self._is_remote_mode = is_remote
        elapsed = time.time() - start_time
        basename = os.path.basename(local_path)
        if is_remote:
            self._remote_base_dir = folder
            # Populate remote file list for navigation
            self._populate_remote_file_list(
                main_window, folder, os.path.isdir(local_path), local_path
            )
            self.show_status_message(f"Loaded remote file: {basename} ({elapsed:.2f}s)")
        else:
            # Clear remote state if we selected a local file
            self._remote_base_dir = None
            self._remote_file_list = []

            # Scan local directory for navigation
            self._scan_directory_files()
            self.show_status_message(f"Loaded local file: {basename} ({elapsed:.2f}s)")
        return loaded

    def _shown_path(self):
        """The file the image shown was opened from, "" with none: not the
        temporary copy a Solar XY or K view of it is."""
        from .compare import image_path

        return image_path(self).rstrip("/")

    def _folder_name(self):
        """What to call the folder stepped through."""
        folder = self._remote_base_dir if self._is_remote_mode else self._file_base_dir
        folder = str(folder or "").rstrip("/")
        return os.path.basename(folder) or folder or "the folder"

    def _scan_directory_files(self, rescan_only=False):
        """List the images beside the one shown that match the filter
        pattern, to step through.

        Args:
            rescan_only: If True, don't change the filter pattern (user manually set it)
        """
        path = self._shown_path()
        if not path:
            return

        # A folder of this computer from here on
        self._is_remote_mode = False
        self._remote_file_list = []
        self._remote_base_dir = None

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
        self._file_list_index = self._place_of(self._shown_path())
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

    def refresh_file_list(self, on_done=None):
        """Look at the folder again without waiting for it: images written
        to it since join the file list in their places, the one shown stays,
        and the position label counts them. ``on_done(added)``, if given, is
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
        if sip.isdeleted(self):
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

    def _prefetch_neighbour_files(self):
        """Start reading the files either side of the current one in the
        background, with the settings the next load will use."""
        from ..processing.prefetch import image_prefetcher

        if getattr(self, "_scanning_folder", False):
            self._prefetch_after_scan = True  # (of the folder it is listing)
            return
        index = getattr(self, "_file_list_index", -1)
        if getattr(self, "_is_remote_mode", False) or index < 0:
            return
        stokes = self.stokes_combo.currentText() if self.stokes_combo else "I"
        if stokes == "Lfrac":
            return  # its read writes a temporary image in the working directory
        try:
            threshold = float(self.threshold_entry.text())
        except (ValueError, AttributeError):
            return
        passed_over = self._unreadable or {}
        following = self._file_list[index + 1 :], reversed(self._file_list[:index])
        neighbours = [next((path for path in files if path not in passed_over), None) for files in following]
        image_prefetcher.schedule(
            [path for path in neighbours if path],
            stokes,
            threshold,
            tuple(self.current_rms_box),
            self._load_target_size(),
            self.sun_limit(),
        )

    def _neighbours(self):
        """The places in the file list before and after the image shown (-1
        and the list's length where it has none). An image the list leaves
        out, by the filter, is between the two its name would be between."""
        if self._file_list_index >= 0:
            return self._file_list_index - 1, self._file_list_index + 1
        # (a server's files are listed whatever the case of their names)
        order = str.lower if self._is_remote_mode else str
        name = order(os.path.basename(self._shown_path()))
        after = sum(order(os.path.basename(path)) < name for path in self._file_list)
        return after - 1, after

    def _update_nav_buttons(self):
        """The buttons, the position label and the File list window follow
        the file list and the place in it of the image shown."""
        if not hasattr(self, "_prev_file_btn"):
            return
        total = len(self._file_list)
        place = self._file_list_index
        before, after = self._neighbours()
        opened = bool(self._shown_path())
        # At the end of a folder of this computer, a step looks there again
        looks = self._can_look_again()
        for button, key, there in (
            (self._first_file_btn, "{", total > 0 and place != 0),
            (self._prev_file_btn, "[", before >= 0),
        ):
            button.setEnabled(there)
            tip = f"{button.accessibleName()} ({key})"
            if not there:
                tip += ": this is the first one" if total else ", once an image is open"
            button.setToolTip(tip)
        for button, key, there in (
            (self._next_file_btn, "]", after < total),
            (self._last_file_btn, "}", total > 0 and place != total - 1),
        ):
            button.setEnabled(there or looks)
            tip = f"{button.accessibleName()} ({key})"
            if not there:
                tip += (
                    ": looks for files written after this one" if looks
                    else ": this is the last one" if total else ", once an image is open"
                )
            button.setToolTip(tip)

        for button, use in (
            (self._filter_btn, f"which files to step through (now {self._file_filter_pattern})"),
            (self._playlist_btn, "the files stepped through, to pick one"),
        ):
            button.setEnabled(opened)
            name = button.accessibleName()
            button.setToolTip(f"{name}: {use}" if opened else f"{name}, once an image is open")

        folder = self._remote_base_dir if self._is_remote_mode else self._file_base_dir
        where = f"{folder}\nFilter: {self._file_filter_pattern}"
        if place >= 0:
            self._file_pos_label.setText(f"{place + 1}/{total}")
            self._file_pos_label.setToolTip(
                f"File {place + 1} of {total}: {os.path.basename(self._file_list[place])}\n{where}"
            )
        elif opened:
            self._file_pos_label.setText(f"—/{total}")
            self._file_pos_label.setToolTip(
                (f"The image shown is not in the list of {total}" if total else "No file listed") + f"\n{where}"
            )
        else:
            self._file_pos_label.setText("—/—")
            self._file_pos_label.setToolTip("Which file of its folder the image is, once one is open")
        self._show_in_file_list()

    def _populate_remote_file_list(
        self, main_window, remote_dir, casa_mode, current_local_path, on_done=None
    ):
        """Populate the file list from a remote directory for navigation
        (async). ``on_done()``, if given, is called when that has ended,
        however it went."""
        # Start async population - don't block UI
        from PyQt5.QtCore import QThread, pyqtSignal

        class PopulateThread(QThread):
            listed = pyqtSignal(list, int)  # entries, current_index
            error = pyqtSignal(str)

            def __init__(self, connection, remote_dir, casa_mode, current_basename):
                super().__init__()
                self.connection = connection
                self.remote_dir = remote_dir
                self.casa_mode = casa_mode
                self.current_basename = current_basename
                self._sftp = None

            def run(self):
                try:
                    import json
                    import shlex

                    # FAST PATH: Try executing a python script on the remote server
                    # This filters on the server side, avoiding huge loops for large directories
                    py_script = """
import os, json, sys, stat
path = sys.argv[1]
entries = []
casa_mode = %s

try:
    with os.scandir(path) as it:
        for e in it:
            name = e.name
            if name.startswith('.'): continue
            
            is_dir = e.is_dir()
            
            include = False
            if casa_mode:
                if is_dir and (name.endswith('.image') or name.endswith('.im')):
                    include = True
            else:
                is_fits = not is_dir and name.lower().endswith(('.fits', '.fts', '.fit'))
                if is_fits: include = True
            
            if include:
                s = e.stat()
                entries.append({
                    'n': name,
                    'd': is_dir,
                    's': s.st_size,
                    'm': s.st_mtime
                })
    print(json.dumps(entries))
except Exception:
    print("[]")
""" % ("True" if self.casa_mode else "False")

                    # Try python3 first, then python
                    cmd = f"python3 -c {shlex.quote(py_script)} {shlex.quote(self.remote_dir)}"
                    try:
                        stdin, stdout, stderr = self.connection.exec_command(
                            cmd, timeout=LISTING_TIMEOUT
                        )

                        # Read output
                        out_data = stdout.read().decode("utf-8").strip()
                    except Exception:
                        out_data = ""  # (a server that runs no commands: SFTP only)

                    entries = []
                    success = False

                    if out_data and out_data.startswith("["):
                        try:
                            raw_entries = json.loads(out_data)
                            from ..remote.ssh_manager import RemoteFileInfo

                            for item in raw_entries:
                                full_path = os.path.join(self.remote_dir, item["n"])
                                info = RemoteFileInfo(
                                    name=item["n"],
                                    path=full_path,
                                    is_dir=item["d"],
                                    size=item["s"],
                                    mtime=item["m"],
                                )
                                entries.append(info)
                            success = True
                        except Exception:
                            pass

                    # FALLBACK: If fast path failed (no python, etc), use slower SFTP loop
                    if not success:
                        if self.connection.is_connected():
                            self._sftp = self.connection.open_sftp()
                            self._sftp.get_channel().settimeout(LISTING_TIMEOUT)
                        else:
                            self.error.emit("Not connected")
                            return

                        import stat

                        from ..remote.ssh_manager import RemoteFileInfo

                        attrs = self._sftp.listdir_attr(self.remote_dir)

                        for attr in attrs:
                            name = attr.filename
                            if name.startswith("."):
                                continue

                            st_mode = attr.st_mode
                            is_dir = stat.S_ISDIR(st_mode)

                            # Pre-filter check
                            include_item = False
                            if self.casa_mode:
                                if is_dir and (
                                    name.endswith(".image") or name.endswith(".im")
                                ):
                                    include_item = True
                            else:
                                # Check extension for FITS files OR CASA images
                                is_fits = not is_dir and name.lower().endswith(
                                    (".fits", ".fts", ".fit")
                                )

                                if is_fits:
                                    include_item = True

                            if include_item:
                                full_path = os.path.join(self.remote_dir, name)
                                info = RemoteFileInfo(
                                    name=name,
                                    path=full_path,
                                    is_dir=is_dir,
                                    size=attr.st_size,
                                    mtime=attr.st_mtime,
                                )
                                entries.append(info)

                    # Sort
                    entries.sort(key=lambda x: x.name.lower())

                    # Find current index
                    current_idx = -1
                    for i, e in enumerate(entries):
                        if e.name == self.current_basename:
                            current_idx = i
                            break

                    self.listed.emit(entries, current_idx)

                except Exception as e:
                    self.error.emit(str(e))
                finally:
                    if self._sftp:
                        try:
                            self._sftp.close()
                        except Exception:
                            pass

        try:
            if (
                not main_window.remote_connection
                or not main_window.remote_connection.is_connected()
            ):
                if on_done is not None:
                    on_done()
                return

            current_basename = os.path.basename(current_local_path)

            thread = PopulateThread(
                main_window.remote_connection, remote_dir, casa_mode, current_basename
            )
            self._populate_thread = thread

            def current():
                """Whether this is the newest listing (an older one may end
                after it), of the folder the tab still steps through."""
                return thread is self._populate_thread and self._remote_base_dir == remote_dir

            def on_listed(entries, current_idx):
                if not current():
                    return
                try:
                    self._remote_file_list = entries
                    self._file_list = [e.path for e in entries]
                    self._file_list_index = current_idx
                    self._update_nav_buttons()
                except RuntimeError:
                    pass  # Widget deleted

            def on_error(msg):
                if not current():
                    return
                logger.warning(f"Failed to populate remote file list: {msg}")
                self._remote_file_list = []
                self._file_list = []
                self._file_list_index = -1
                try:
                    self._update_nav_buttons()
                    self.show_status_message(f"Could not list {remote_dir}: {msg}")
                except RuntimeError:
                    pass

            thread.listed.connect(on_listed)
            thread.error.connect(on_error)
            track_thread(thread, f"Listing {remote_dir}…", self)
            FileNavigationMixin._remote_listings.add(thread)
            thread.finished.connect(
                lambda t=thread: FileNavigationMixin._remote_listings.discard(t)
            )
            if on_done is not None:
                thread.finished.connect(on_done)
            thread.start()

        except Exception as e:
            logger.warning(f"Failed to start remote file list population: {e}")
            self._remote_file_list = []
            self._file_list = []
            self._file_list_index = -1
            self._update_nav_buttons()
            if on_done is not None:
                on_done()

    def _load_remote_file(self, remote_path):
        """Download and load a remote file for navigation. Returns what
        on_visualization_changed does (True once shown, None if the user
        cancelled), False if it could not be downloaded."""
        # The download's dialog leaves the file list's window usable
        if getattr(self, "_loading_remote", False):
            self.show_status_message("Still loading the last image")
            return False
        self._loading_remote = True
        try:
            return self._fetch_and_show_remote_file(remote_path)
        finally:
            self._loading_remote = False

    def _fetch_and_show_remote_file(self, remote_path):
        from pathlib import Path

        main_window = self.window()
        if not main_window or not hasattr(main_window, "remote_connection"):
            return False

        if (
            not main_window.remote_connection
            or not main_window.remote_connection.is_connected()
        ):
            self.show_status_message("Not connected to the server")
            return False

        try:
            from PyQt5.QtCore import QEventLoop, Qt, QTimer
            from PyQt5.QtWidgets import QProgressDialog

            from ..remote.download_thread import DownloadThread

            self._await_ending_download()

            # Get the remote file info (on a thread: with the window held up
            # here, the health check could not notice a dead connection)
            name = os.path.basename(remote_path)
            entry = run_in_thread(
                self,
                f"Checking {name} on the server…",
                main_window.remote_connection.get_file_info,
                remote_path,
            )

            # Check cache first
            cached_path = main_window.remote_cache.get_cached_path(
                main_window.remote_connection.host,
                remote_path,
                entry.mtime,
                entry.size,
            )

            if cached_path:
                local_path = str(cached_path)
            else:
                # Download the file with progress dialog (NON-BLOCKING Main Thread)
                local_path = main_window.remote_cache.get_cache_path(
                    main_window.remote_connection.host,
                    remote_path,
                )

                # Create progress dialog
                progress = QProgressDialog(
                    f"Downloading {name}…",
                    "Cancel",
                    0,
                    100,
                    self,
                )
                progress.setWindowTitle("Downloading")
                progress.setWindowModality(Qt.WindowModal)
                progress.setMinimumDuration(0)
                progress.setValue(0)

                # Setup Download Thread
                download_thread = DownloadThread(
                    main_window.remote_connection,
                    remote_path,
                    str(local_path),
                    is_directory=entry.is_dir,
                )

                # Store local variables to capture result
                download_result = {"success": False, "error": None, "path": None}

                # Create local event loop to wait for thread
                loop = QEventLoop()

                def on_progress(transferred, total):
                    if total > 0:
                        percent = int(100 * transferred / total)
                        progress.setValue(percent)
                        if total > 1024 * 1024:
                            progress.setLabelText(
                                f"Downloading {name}…\n"
                                f"{transferred / (1024**2):.1f} / {total / (1024**2):.1f} MB"
                            )
                        else:
                            progress.setLabelText(
                                f"Downloading {name}…\n"
                                f"{transferred / 1024:.1f} / {total / 1024:.1f} KB"
                            )

                def on_finished(path):
                    download_result["success"] = True
                    download_result["path"] = path
                    loop.quit()

                def on_error(msg):
                    download_result["success"] = False
                    download_result["error"] = msg
                    loop.quit()

                def on_cancel():
                    # At once: the thread sees this only when data next
                    # arrives, which on a stalled link may be never
                    download_thread.cancel()
                    download_result["cancelled"] = True
                    loop.quit()

                download_thread.progress.connect(on_progress)
                download_thread.phase.connect(progress.setLabelText)
                download_thread.finished.connect(on_finished)
                download_thread.error.connect(on_error)
                progress.canceled.connect(on_cancel)

                # Safety watchdog: if download thread terminates without
                # emitting finished/error (e.g. crash in native code, OS
                # kill, etc.), force-quit the event loop so the UI doesn't
                # hang forever.
                safety_timer = QTimer()

                def check_thread_health():
                    if download_thread.isFinished() and loop.isRunning():
                        download_result["success"] = False
                        download_result["error"] = (
                            "Download thread terminated unexpectedly. "
                            "The connection may have been lost."
                        )
                        loop.quit()

                safety_timer.timeout.connect(check_thread_health)
                safety_timer.start(2000)  # Check every 2 seconds

                # Start thread and show dialog
                download_thread.start()
                progress.show()

                # Wait for completion
                loop.exec_()

                safety_timer.stop()
                # (Closing the dialog is also heard as Cancel)
                progress.canceled.disconnect(on_cancel)
                download_thread.progress.disconnect(on_progress)
                progress.close()
                if download_result.get("cancelled"):
                    FileNavigationMixin._ending_download = download_thread
                else:
                    download_thread.wait()  # Ensure thread is joined

                if not download_result["success"]:
                    if download_result["error"]:
                        raise Exception(download_result["error"])
                    else:
                        raise InterruptedError("Download cancelled")  # User cancelled

                local_path = download_result["path"]

                # Mark as cached
                main_window.remote_cache.mark_cached(
                    main_window.remote_connection.host,
                    remote_path,
                    Path(local_path),
                    entry.mtime,
                    entry.size,
                )

            # Load the file: a dynamic spectrum in its own viewer
            if fits_kind(local_path) == SPECTRUM:
                return main_window.open_spectrum(local_path)
            self._reset_hpc_state()
            self.imagename = local_path
            self.dir_entry.setText(local_path)
            self.invalidate_contours()
            self.figure.clear()
            shown = self.on_visualization_changed(dir_load=True)
            self.update_tab_name_from_path(local_path)

            return shown

        except InterruptedError:
            # User cancelled the download
            self.show_status_message("Download cancelled")
            return None
        except Cancelled:
            self.show_status_message("Cancelled")
            return None
        except Exception as e:
            logger.error(f"Failed to load remote file: {e}")
            self.show_status_message(f"Failed to load remote file: {e}")
            return False

    def _await_ending_download(self):
        """Wait for the download cancelled last, if it runs yet: it replaces
        the shared SFTP channel when it stops, under any transfer started
        before that, and it writes to the same cached file. Cancelling this
        wait raises Cancelled."""
        from ..remote.download_thread import TRANSFER_STALL_TIMEOUT

        thread = FileNavigationMixin._ending_download
        if thread is None or thread.isFinished():
            return
        # (A stalled link ends it at its timeout, then a reconnect)
        limit_ms = (TRANSFER_STALL_TIMEOUT + 60) * 1000
        if not run_in_thread(self, "Stopping the last download…", thread.wait, limit_ms):
            raise RuntimeError("the last download has not stopped yet, try again in a moment")

    def _load_file_index(self, new_index, done="Loaded", kind=None):
        """Load file ``new_index`` of the file list (as next/previous do);
        once it is shown, the status bar says ``done`` and its name. A
        dynamic spectrum in the list goes to the Dynamic Spectrum Viewer and
        the tab keeps its image. ``kind``: what the file holds (fits_kind),
        where that has been read."""
        new_path = self._file_list[new_index]
        if not self._is_remote_mode:
            try:
                kind = kind or run_in_thread(self, self.load_label(new_path), fits_kind, new_path)
            except Cancelled:
                self.show_status_message(f"Loading {os.path.basename(new_path)} cancelled")
                return None
            if kind == SPECTRUM:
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
        frame, unit, unit_first = self._converted_view()
        self._step_view = self._view_shown(turned=frame is not None)
        self._step_display = self._shown_display() if self.range_locked else None
        # The file as it is stays unseen when a converted view follows it
        held = (frame or unit) and self.canvas.updatesEnabled()
        if held:
            self.canvas.setUpdatesEnabled(False)
        try:
            if self._is_remote_mode:
                shown = self._load_remote_file(new_path)
            else:
                shown = self.on_visualization_changed(dir_load=True, path=new_path)
            if shown:
                self._convert_as_before(frame, unit, unit_first)
            elif self.imagename == before[1]:
                self._file_list_index = before[0]  # the image stayed
            if not self._is_remote_mode:
                self._note_readable(new_path, shown)
                if self._file_list[new_index : new_index + 1] != [new_path]:
                    # (the folder was looked at meanwhile: other places)
                    self._file_list_index = self._place_of(new_path if shown else self._shown_path())
        finally:
            view, self._step_view = self._step_view, None
            self._step_display = None
            self._marks_carried = None
            # (still on the file as it is: its conversion did not come)
            unconverted, self._passing_image = getattr(self, "_passing_image", False), False
            if held:
                self.canvas.setUpdatesEnabled(True)
                self.canvas.update()

        if unconverted and shown:
            self._settle_marks(view)
        self._update_nav_buttons()
        if shown:
            self.show_status_message(self.with_range_note(f"{done} {os.path.basename(new_path)}"))
        return shown

    def _converted_view(self):
        """(sky frame, unit, unit first) the image shown was converted to
        with the RA/Dec | Solar XY and Jy/beam | K controls: "radec" or
        "solar", "jy" or "k", each None where it is shown as the file is;
        and, converted both ways, whether the unit was converted first."""
        native = getattr(self, "_native_view", None)
        if native is None or self.current_image_data is None:
            return None, None, False
        kind, scale = self._view_kind()
        frame = kind if kind and native[0] and kind != native[0] else None
        unit = scale if scale and native[1] and scale != native[1] else None
        # (the unit's conversion is shown itself when it came last)
        unit_first = bool(frame and unit) and self.imagename != getattr(self, "_tb_temp_file", None)
        return frame, unit, unit_first

    def _convert_as_before(self, frame, unit, unit_first=False):
        """The image just loaded, converted to the sky frame and unit the
        one before it was shown in (``_converted_view``), as the controls
        would, and in the order they did: each control then goes back the
        way it went for the image before. A conversion that fails says so
        in the status bar, and the other is not tried; one cancelled
        leaves the image as the file is, and the next step then converts
        nothing."""
        conversions = [(self._to_frame, frame), (self._to_unit, unit)]
        if unit_first:
            conversions.reverse()
        for convert, wanted in conversions:
            if wanted and not convert(wanted):
                return

    def _to_frame(self, frame):
        """Show the image in the sky frame ``frame``; whether it is."""
        kind = self._view_kind()[0]
        if kind and kind != frame and self.hpc_btn.isEnabled():
            quiet, self._quiet_conversion = getattr(self, "_quiet_conversion", False), True
            try:
                self.launch_helioprojective_viewer()
            finally:
                self._quiet_conversion = quiet
        return self._view_kind()[0] == frame

    def _to_unit(self, unit):
        """Show the image in ``unit`` ("jy" or "k"); whether it is."""
        scale = self._view_kind()[1]
        if scale and scale != unit and self.tb_btn.isEnabled():
            self._toggle_tb_mode()
        return self._view_kind()[1] == unit

    def _note_readable(self, path, shown):
        """The file at ``path`` opened (``shown``) or would not (False):
        steps pass over it from now on, until it changes."""
        if self._unreadable is None:
            self._unreadable = {}
        if shown:
            self._unreadable.pop(path, None)
        elif shown is False:
            try:
                self._unreadable[path] = run_in_thread(self, self.load_label(path), file_signature, path)
            except Cancelled:
                pass  # (it is tried again)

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
        may_look = forward and self._can_look_again()
        if kind == "last" and may_look:
            self._look_again()
            may_look = False
        path, unfinished = self._first_image(kind)
        if path is None and may_look and self._look_again():
            path, unfinished = self._first_image(kind)
        if path is not None:
            return path

        folder = self._folder_name()
        if unfinished:
            why = f"{os.path.basename(unfinished)} is still being written"
        elif self._places_ahead(kind):
            why = (
                f"No image {'after' if forward else 'before'} this one in {folder}: only "
                "dynamic spectra, or files that could not be read"
            )
        elif forward and self._can_look_again():
            why = f"No newer file in {folder}"
        elif self._file_list:
            why = f"This is the {'last' if forward else 'first'} file in {folder}"
        else:
            return None
        self._say_of_step(why)
        return None

    def _places_ahead(self, kind):
        """The places in the file list a step looks for an image at, in its
        order: from the image's neighbour or the list's end, short of the
        image itself."""
        before, after = self._neighbours()
        total = len(self._file_list)
        places = {
            "prev": range(before, -1, -1),
            "next": range(after, total),
            "first": range(total),
            "last": range(total - 1, -1, -1),
        }[kind]
        if self._file_list_index in places:
            places = places[: places.index(self._file_list_index)]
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
            shown = self._load_file_index(self._file_list.index(path), done, IMAGE)
        if shown is not None:
            self._stepped(kind)
        return shown

    def step_by_key(self, kind):
        """One of the keys [ ] { }: a step ("prev", "next", "first" or
        "last"), unless it came in behind the last one. The repeats of a held
        key wait out a slow image, and would go on stepping long after it is
        let go."""
        if self._step_settling or time.monotonic() - self._last_step_end < STEP_BEHIND_S:
            return False
        try:
            return getattr(self, f"_on_{kind}_file")()
        finally:
            # (a timer of 0 ms fires once the input waiting has been handled)
            self._step_settling = True
            QTimer.singleShot(0, self._step_settled)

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

    def _show_filter_dialog(self):
        """Ask which files of the folder to step through"""
        from ..dialogs.file_list import FileFilterDialog

        dialog = FileFilterDialog(self)
        asked = dialog.exec_() == FileFilterDialog.Accepted
        dialog.deleteLater()
        if asked:
            self.set_file_filter(dialog.pattern())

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

    def set_file_filter(self, pattern):
        """Step through the files matching the glob ``pattern`` (all of them
        with none)."""
        import fnmatch

        self._file_filter_pattern = pattern or "*"
        if self._is_remote_mode:
            # Filter the remote file list using the pattern
            filtered = [
                e
                for e in self._remote_file_list
                if fnmatch.fnmatch(e.name, self._file_filter_pattern)
            ]
            self._file_list = [e.path for e in filtered]

            # Find current file in filtered list
            current_basename = (
                os.path.basename(self.imagename) if self.imagename else ""
            )
            self._file_list_index = -1
            for i, e in enumerate(filtered):
                if e.name == current_basename:
                    self._file_list_index = i
                    break

            self._update_nav_buttons()
        else:
            self._scan_directory_files(rescan_only=True)

        found = len(self._file_list)
        self.show_status_message(
            f"{found or 'No'} file{'' if found == 1 else 's'} in {self._folder_name()} "
            f"match{'es' if found == 1 else ''} {self._file_filter_pattern}"
        )

    def _show_playlist_dialog(self):
        """The File list window: the files stepped through, to pick one"""
        from ..dialogs.file_list import FileListWindow

        window = self._file_list_window
        if window is not None and not sip.isdeleted(window):
            window.raise_()
            window.activateWindow()
            return
        window = FileListWindow(self)
        window.setAttribute(Qt.WA_DeleteOnClose)
        self._file_list_window = window
        self._open_dialogs.append(window)
        window.destroyed.connect(lambda: self._file_list_closed(window))
        window.show()

    def _file_list_closed(self, window):
        if self._file_list_window is window:
            self._file_list_window = None
        if window in self._open_dialogs:
            self._open_dialogs.remove(window)

    def _show_in_file_list(self):
        """The File list window, if open, shows the files there are now."""
        window = self._file_list_window
        if window is not None and not sip.isdeleted(window):
            window.refresh()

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
