"""
Opening files and stepping through a folder (of this computer or a server).
"""

import logging
from contextlib import nullcontext
import os
import posixpath
import time
from typing import NamedTuple

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtWidgets import (
    QLineEdit,
)

from ..processing.fits_io import SPECTRUM, fits_kind, is_fits
from ..ui.activity import begin_activity
from ..ui.background import Cancelled, run_in_thread
from ..ui.errors import show_error
from ..ui.open_image import choose_image
from ..ui.recent_files import forget_image, last_image_folder, remember_image
from ..ui.styles import SPACE_S, set_hand_cursor
from ..ui.widgets import dialog_layout

logger = logging.getLogger(__name__)


from ..ui.geometry import fit_to_screen

# A key's step this soon after the last one ended (s) came in behind it
STEP_BEHIND_S = 0.015


def _is_image_table(path):
    """Whether the folder ``path`` is a CASA image, however it is named."""
    try:
        with open(os.path.join(path, "table.info")) as f:
            return "Image" in f.readline()
    except (OSError, UnicodeDecodeError):
        return False


def _own_pattern(path):
    """The glob of what is named like ``path``: by its extension, as written
    (.FITS, .fit, .fits.gz, .im), or anything if it has none."""
    stem, extension = os.path.splitext(os.path.basename(path))
    if extension.lower() in (".gz", ".fz"):
        extension = os.path.splitext(stem)[1] + extension
    return f"*{extension}"


def _images_in_folder(folder, pattern):
    """The FITS files and CASA images in ``folder`` matching the glob
    ``pattern``, sorted. On a thread: a network disk can take its time."""
    import fnmatch

    images = []
    for item in os.listdir(folder):
        item_path = os.path.join(folder, item)

        # Check if it matches the filter pattern
        if not fnmatch.fnmatch(item, pattern):
            continue

        # Include FITS files
        if is_fits(item_path):
            images.append(item_path)
        # Include CASA images (a Measurement Set is a table too)
        elif _is_image_table(item_path):
            images.append(item_path)
    # Sort alphabetically
    return sorted(images)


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


class FileNavigationMixin:
    """File selection, directory scanning, prev/next/first/last, filter and playlist.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``contour_layers``, ``dir_entry``, ``figure``, ``_file_pos_label``,
    ``_first_file_btn``, ``_last_file_btn``, ``_next_file_btn``,
    ``on_visualization_changed``, ``_open_dialogs``, ``_prev_file_btn``,
    ``_load_target_size``, ``_reset_hpc_state``,
    ``show_status_message``, ``stokes_combo``, ``threshold_entry``,
    ``update_tab_name_from_path``, ``window``
    """

    # Remote folder listings still running (one replaced by a newer listing
    # runs on to its end), kept from the garbage collector until they end:
    # a QThread dropped while it runs aborts the app
    _remote_listings: set = set()
    # The download cancelled last, which stops only at its next data, so
    # kept likewise (see _await_ending_download)
    _ending_download = None
    _last_step_end = 0.0  # when the last next/previous step ended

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
        self._reset_hpc_state()  # Clear HPC state for new image
        self._is_remote_mode = False
        self._remote_file_list = []
        self._remote_base_dir = None
        self._server_image = None
        self.imagename = path
        self.dir_entry.setText(path)
        # Clear contour data so it gets reloaded for new image
        self.invalidate_contours()
        # Clear figure to prevent restoring old view limits
        self.figure.clear()
        # In a page, the image opens to the frame and view of the panes it
        # follows (once its folder is scanned: a conversion renames it)
        page = getattr(self, "page", None)
        with page.sync.joining(self) if page is not None else nullcontext():
            loaded = self.on_visualization_changed(dir_load=True)
            self.update_tab_name_from_path(path)  # Update tab name
            if loaded:
                remember_image(path)
                self.show_status_message(
                    f"Loaded {os.path.basename(path.rstrip('/'))} in {time.time() - start_time:.2f} s"
                )
            elif loaded is False:  # unreadable (None: the user cancelled)
                forget_image(path)
            # Scan directory for file navigation
            self._scan_directory_files()
        return loaded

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
        if not is_remote:
            return self.open_image_path(local_path)
        start_time = time.time()
        self._reset_hpc_state()
        self.imagename = local_path
        source = main_window.remote_cache.remote_source(local_path)
        path = source[1] if source else posixpath.join(folder, os.path.basename(local_path))
        self._note_server_image(main_window, local_path, path)
        # The folder's images named like it, as for a local image (and not
        # those of the folder stepped through before, till this is listed)
        self._file_filter_pattern = _own_pattern(path)
        self._remote_file_list = []
        self._filter_server_images()
        self.invalidate_contours()
        self.figure.clear()
        # In a page, the image opens to the frame and view of the panes it
        # follows
        page = getattr(self, "page", None)
        with page.sync.joining(self) if page is not None else nullcontext():
            loaded = self.on_visualization_changed(dir_load=True)
            self.update_tab_name_from_path(local_path)
            if loaded:
                self.show_status_message(
                    f"Loaded {posixpath.basename(path)} in {time.time() - start_time:.2f} s"
                )
            self._populate_remote_file_list()
        return loaded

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

    def _note_server_image(self, main_window, copy, path):
        """The tab shows ``copy``, of the image ``path`` on the server: it
        steps through the folder there, and the path field says where the
        image is."""
        from ..remote.file_cache import server_name

        connection = main_window.remote_connection
        self._server_image = ServerImage(
            server_name(connection), connection.connection_info, path, copy
        )
        self._is_remote_mode = True
        self._remote_base_dir = posixpath.dirname(path)

        field = self.dir_entry
        if field.text() != self._server_image.place:
            field.setText(self._server_image.place)
            usual = field.toolTip()

            def another():
                field.textChanged.disconnect(another)
                field.setToolTip(usual)

            field.setToolTip(f"On the server. Its copy here is {copy}\n\n{usual}")
            field.textChanged.connect(another)

    def copy_is_here(self):
        """Whether the file shown is there to be read again. The copy of a
        server's image may be gone (the cache was cleared in another window):
        it is then fetched again, or the status bar says why not."""
        image = self._server_image
        if image is None or self.imagename != image.copy or os.path.exists(image.copy):
            return True
        copy = self._load_remote_file(image.path)
        if not copy:
            return False
        self.imagename = copy
        self._note_server_image(self.window(), copy, image.path)
        return True

    def _scan_directory_files(self, rescan_only=False):
        """Scan the base directory for FITS/image files matching the filter pattern

        Args:
            rescan_only: If True, don't change the filter pattern (user manually set it)
        """
        import os

        if not self.imagename:
            return

        # Ensure we're in local mode when scanning local directory
        self._is_remote_mode = False
        if hasattr(self, "_remote_file_list"):
            self._remote_file_list = []
        if hasattr(self, "_remote_base_dir"):
            self._remote_base_dir = None

        # The folder holding the image (a CASA image is a folder, and a path
        # to one may end in a slash)
        imagename = self.imagename.rstrip("/")
        self._file_base_dir = os.path.dirname(imagename)
        default_pattern = _own_pattern(imagename)

        if not self._file_base_dir:
            self._file_base_dir = "."

        # Always update filter pattern to match current file's extension when opening a new file
        if not rescan_only:
            # Update filter pattern to match the extension of the currently opened file
            self._file_filter_pattern = default_pattern

        # Get all items in directory
        self._scanning_folder = True
        try:
            self._file_list = run_in_thread(
                self,
                f"Listing {os.path.basename(self._file_base_dir.rstrip('/')) or self._file_base_dir}…",
                _images_in_folder,
                self._file_base_dir,
                self._file_filter_pattern,
            )
        except Exception as e:
            if isinstance(e, Cancelled):
                self.show_status_message("Listing the folder cancelled")
            else:
                logger.error(f"Error scanning directory: {e}")
                self.show_status_message(f"Error scanning directory: {e}")
            self._file_list = []
            self._file_list_index = -1
            self._update_nav_buttons()
            return
        finally:
            self._scanning_folder = False

        # Find current file index
        current_path = os.path.abspath(self.imagename)
        self._file_list_index = -1
        for i, path in enumerate(self._file_list):
            if os.path.abspath(path) == current_path:
                self._file_list_index = i
                break

        self._update_nav_buttons()
        if getattr(self, "_prefetch_after_scan", False):
            self._prefetch_after_scan = False
            self._prefetch_neighbour_files()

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
        neighbours = [
            self._file_list[i]
            for i in (index + 1, index - 1)
            if 0 <= i < len(self._file_list)
        ]
        image_prefetcher.schedule(
            neighbours,
            stokes,
            threshold,
            tuple(self.current_rms_box),
            self._load_target_size(),
            self.sun_limit(),
        )

    def _update_nav_buttons(self):
        """Update navigation button states and position label"""
        if not hasattr(self, "_prev_file_btn"):
            return

        # Enable/disable buttons based on position
        has_prev = self._file_list_index > 0
        has_next = (
            self._file_list_index >= 0
            and self._file_list_index < len(self._file_list) - 1
        )
        # Nothing to step to while the server of the images is not connected
        away = self._why_away() if self._is_remote_mode and self._server_connection() is None else ""
        if away:
            has_prev = has_next = False

        # First/Prev need previous files, Next/Last next ones
        buttons = (self._first_file_btn, self._prev_file_btn, self._next_file_btn, self._last_file_btn)
        if not hasattr(self, "_nav_tips"):
            self._nav_tips = [button.toolTip() for button in buttons]
        for button, enabled, tip in zip(buttons, (has_prev, has_prev, has_next, has_next), self._nav_tips):
            button.setEnabled(enabled)
            button.setToolTip(away or tip)

        # Update position label
        total = len(self._file_list)
        if total > 0:
            if self._file_list_index >= 0:
                current = self._file_list_index + 1
                filename = os.path.basename(self._file_list[self._file_list_index])
                self._file_pos_label.setText(f"{current}/{total}")
                self._file_pos_label.setToolTip(
                    f"File {current} of {total}: {filename}\nFilter: {self._file_filter_pattern}"
                    + (f"\n\n{away}" if away else "")
                )
            else:
                # Current file not in filtered list
                self._file_pos_label.setText(f"-/{total}")
                self._file_pos_label.setToolTip(
                    f"Current file excluded by filter\n{total} matching files found\nFilter: {self._file_filter_pattern}"
                )
        else:
            self._file_pos_label.setText("")
            self._file_pos_label.setToolTip(
                f"No files match filter: {self._file_filter_pattern}"
                if self._file_filter_pattern != "*"
                else "No files found"
            )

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

    def _populate_remote_file_list(self, on_done=None):
        """List the server's folder the tab steps through, in a thread.
        ``on_done()``, if given, is called when that has ended, however it
        went."""
        connection, folder = self._server_connection(), self._remote_base_dir
        self._update_nav_buttons()
        if connection is None:
            if on_done is not None:
                QTimer.singleShot(0, on_done)
            return
        from ..remote.remote_file_browser import ListDirectoryThread, RemoteFileBrowser, base_finished

        # (the listing the image was just chosen from will do)
        listed = RemoteFileBrowser.listed_lately(connection, folder)
        if listed is not None:
            self._populate_thread = None
            self._take_server_listing(listed)
            if on_done is not None:
                QTimer.singleShot(0, on_done)
            return

        thread = ListDirectoryThread(connection, folder, sizes=False)
        self._populate_thread = thread

        def current():
            """Whether this is the newest listing (an older one may end
            after it), of the folder the tab still steps through."""
            return thread is self._populate_thread and self._remote_base_dir == folder

        def on_listed(entries):
            if current():
                self._take_server_listing(entries)

        def on_error(reason):
            if current():
                logger.warning(f"Failed to list {folder} on the server: {reason}")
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
        folder: what the remote browser calls one, FITS or CASA."""
        from ..remote.browser_parts import IMAGES, kind_of

        images = [e for e in entries if not e.name.startswith(".") and kind_of(e) in IMAGES]
        self._remote_file_list = sorted(images, key=lambda e: e.name.lower())
        self._filter_server_images()
        try:
            self._update_nav_buttons()
        except RuntimeError:
            pass  # (the tab was closed meanwhile)

    def _filter_server_images(self):
        """The file list: the images of the server's folder that match the
        filter, and which of them is shown."""
        import fnmatch

        shown = self._server_image.path if self._server_image is not None else None
        self._file_list = [
            e.path for e in self._remote_file_list if fnmatch.fnmatch(e.name, self._file_filter_pattern)
        ]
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
        from ..remote.download_thread import look_up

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
        return copy or self._download_with_dialog(connection, cache, remote_path, info)

    def _download_with_dialog(self, connection, cache, remote_path, info):
        """Fetch ``remote_path`` (``info``: as the server has it) into
        ``cache``, its progress in a dialog; returns the copy's path."""
        from PyQt5.QtCore import QEventLoop
        from PyQt5.QtWidgets import QProgressDialog

        from ..remote.browser_parts import progress_text
        from ..remote.download_thread import DownloadThread

        name = os.path.basename(remote_path)
        progress = QProgressDialog(f"Downloading {name}…", "Cancel", 0, 0, self)
        progress.setWindowTitle("Downloading")
        progress.setWindowModality(Qt.WindowModal)
        progress.setMinimumDuration(0)
        progress.setMinimumWidth(380)
        progress.setAutoReset(False)  # (at 100%: the image is about to come)

        thread = DownloadThread(connection, cache, remote_path, info)
        loop = QEventLoop()
        got = {}

        def on_progress(done, total):
            if total > 0:
                progress.setRange(0, 1000)
                progress.setValue(int(1000 * done / total))
                progress.setLabelText(f"Downloading {name}…\n{progress_text(done, total)}")

        def end(**what):
            got.update(what)
            loop.quit()

        def on_cancel():
            thread.cancel()
            end(cancelled=True)  # (at once, whatever the thread waits on)

        thread.progress.connect(on_progress)
        thread.phase.connect(progress.setLabelText)
        thread.finished.connect(lambda copy: end(copy=copy))
        thread.error.connect(lambda reason: end(error=reason))
        progress.canceled.connect(on_cancel)

        # Safety watchdog: a thread that dies without a word (a crash in
        # native code) must not leave the window waiting for ever
        watchdog = QTimer()
        watchdog.timeout.connect(
            lambda: thread.isFinished() and end(error="the download ended unexpectedly")
        )
        watchdog.start(2000)
        thread.start()
        progress.show()
        loop.exec_()
        watchdog.stop()
        # (Closing the dialog is also heard as Cancel)
        progress.canceled.disconnect(on_cancel)
        thread.progress.disconnect(on_progress)
        progress.close()
        progress.deleteLater()

        if got.get("cancelled"):
            FileNavigationMixin._ending_download = thread
            raise InterruptedError("Download cancelled")
        thread.wait()
        if "error" in got:
            raise RuntimeError(got["error"])
        return got["copy"]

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

    def _load_file_index(self, new_index, done="Loaded", stepping=False):
        """Load file ``new_index`` of the file list (as next/previous do);
        once it is shown, the status bar says ``done`` and its name. A
        dynamic spectrum in the list goes to the Dynamic Spectrum Viewer and
        the tab keeps its image; ``stepping``, SPECTRUM is returned instead,
        to step over it."""
        new_path = listed_path = self._file_list[new_index]
        if self._is_remote_mode:
            new_path = self._load_remote_file(listed_path)
            if not new_path:
                return new_path  # the image stays
            # (the list may have changed under the download)
            new_index = self._file_list.index(listed_path) if listed_path in self._file_list else -1
        if fits_kind(new_path) == SPECTRUM:
            if stepping:
                return SPECTRUM
            main_window = self.window()
            if hasattr(main_window, "open_spectrum"):
                return main_window.open_spectrum(new_path)
            return False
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
            self._reset_hpc_state()
            self.imagename = new_path
            if self._is_remote_mode:
                self._note_server_image(self.window(), new_path, listed_path)
            else:
                self.dir_entry.setText(new_path)
            self.invalidate_contours()
            # Cleared: the view of the image before is put back by the
            # drawing itself, where the new one fits it (_step_view)
            self.figure.clear()
            shown = self.on_visualization_changed(dir_load=True)
            self.update_tab_name_from_path(new_path)
            if shown:
                self._convert_as_before(frame, unit, unit_first)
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

    def _step_file(self, start, step, done="Loaded"):
        """Load the first image from ``start`` on, ``step`` places at a time:
        next/previous step over dynamic spectra, which have their own viewer."""
        index = start
        while 0 <= index < len(self._file_list):
            path = self._file_list[index]
            spectrum = (
                self._spectrum_on_server(path) if self._is_remote_mode else fits_kind(path) == SPECTRUM
            )
            if spectrum is None:
                return None  # cancelled
            if not spectrum:
                shown = self._load_file_index(index, done, stepping=True)
                if shown != SPECTRUM:
                    return shown
            index += step
        return False

    def _spectrum_on_server(self, path):
        """Whether the server's file ``path`` is known to hold a dynamic
        spectrum: from its copy here, else, if it is named as one, from its
        header (it can be large, and is only stepped over). None if the user
        cancelled reading that."""
        from ..remote.browser_parts import header_kind, kind_of
        from ..remote.remote_file_browser import header_text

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

    def _behind_last_step(self):
        """Whether this is a key's step that came in behind the last one: the
        repeats of a held key wait out a slow image, and would go on stepping
        long after it is let go. (Each click of a button counts.)"""
        now = time.monotonic()
        behind = self.sender() is None and now - self._last_step_end < STEP_BEHIND_S
        if behind:
            self._last_step_end = now
        return behind

    def _step_and_tell(self, start, step, kind, done="Loaded"):
        """Step, and the panes following this one step too unless the user
        cancelled. Returns what _step_file does; the _on_*_file methods
        return False when there was nothing to do, so None always means
        cancelled."""
        # (the panes that step with this one take its range once they
        # have: compare_sync's stepping and frame_stepped)
        page = getattr(self, "page", None)
        with page.sync.stepping(self) if page is not None else nullcontext():
            shown = self._step_file(start, step, done)
        if shown is not None:
            self._stepped(kind)
        if kind in ("prev", "next"):
            self._last_step_end = time.monotonic()
        return shown

    def _on_prev_file(self):
        """Load the previous file in the file list"""
        if self._file_list_index <= 0 or self._behind_last_step():
            return False
        return self._step_and_tell(self._file_list_index - 1, -1, "prev")

    def _on_next_file(self):
        """Load the next file in the file list"""
        if (
            self._file_list_index < 0
            or self._file_list_index >= len(self._file_list) - 1
            or self._behind_last_step()
        ):
            return False
        return self._step_and_tell(self._file_list_index + 1, 1, "next")

    def _on_first_file(self):
        """Load the first file in the file list"""
        if not self._file_list or self._file_list_index <= 0:
            return False
        return self._step_and_tell(0, 1, "first", "Loaded first file:")

    def _on_last_file(self):
        """Load the last file in the file list"""
        if not self._file_list or self._file_list_index >= len(self._file_list) - 1:
            return False
        return self._step_and_tell(len(self._file_list) - 1, -1, "last", "Loaded last file:")

    def _show_filter_dialog(self):
        """Show a dialog to set the file filter pattern"""
        from PyQt5.QtWidgets import QInputDialog

        from PyQt5.QtWidgets import QLabel

        ask = QInputDialog(self)
        ask.setWindowTitle("File filter pattern")
        ask.setLabelText(
            "The files to step through. * stands for any part of a name, "
            "as in *-image.fits, chunk_*.fits or *.image"
        )
        ask.setTextValue(self._file_filter_pattern)
        ask.setOkButtonText("Apply")
        for label in ask.findChildren(QLabel):
            label.setWordWrap(True)  # (the line breaks where the dialog's width ends)
        ask.setMinimumWidth(380)
        ok = ask.exec_() == QInputDialog.Accepted
        pattern = ask.textValue()

        if ok:
            self._file_filter_pattern = pattern if pattern else "*"

            # Check if in remote mode
            if self._is_remote_mode:
                self._filter_server_images()
                self._update_nav_buttons()
            else:
                # Local mode - rescan directory
                self._scan_directory_files(rescan_only=True)

            if self._file_list:
                self.show_status_message(
                    f"Found {len(self._file_list)} files matching '{self._file_filter_pattern}'"
                )
            else:
                self.show_status_message(
                    f"No files found matching '{self._file_filter_pattern}'"
                )

            # If playlist dialog is open, refresh it to show new filtered list
            if hasattr(self, "_playlist_dialog") and self._playlist_dialog:
                try:
                    if self._playlist_dialog.isVisible():
                        # Close and re-open to refresh with new filter/list
                        # This is the simplest way to ensure all widgets (badge, list) are updated
                        # We use QTimer to avoid potential issues with closing/opening in the same event
                        QTimer.singleShot(
                            0, lambda: self._show_playlist_dialog(force_refresh=True)
                        )
                except RuntimeError:
                    self._playlist_dialog = None

    def _show_playlist_dialog(self, force_refresh=False):
        """Show a non-modal dialog listing all files in the current file list"""
        from PyQt5.QtWidgets import (
            QDialog,
            QHBoxLayout,
            QLabel,
            QListWidget,
            QListWidgetItem,
        )

        from ..ui.widgets import button_bar

        # Check if file list exists
        if not self._file_list and not self._is_remote_mode:
            self.show_status_message("No files found. Load an image first.")
            return

        # If dialog already exists and is visible, just raise it (unless force_refresh is True)
        if hasattr(self, "_playlist_dialog") and self._playlist_dialog is not None:
            try:
                if self._playlist_dialog.isVisible():
                    if force_refresh:
                        self._playlist_dialog.close()
                    else:
                        self._playlist_dialog.raise_()
                        self._playlist_dialog.activateWindow()
                        return
            except RuntimeError:
                # Dialog was deleted, create a new one
                self._playlist_dialog = None

        dialog = QDialog(self)
        dialog.setWindowTitle("File list")
        set_hand_cursor(dialog)
        dialog.setMinimumSize(440, 300)  # (the search field, and names as long as a LOFAR image's whole)
        fit_to_screen(dialog, 550, 700)

        # Store reference to prevent garbage collection
        self._playlist_dialog = dialog

        layout = dialog_layout(dialog)

        # Search box, with the filter and file count beside it
        header_layout = QHBoxLayout()
        header_layout.setSpacing(SPACE_S)

        search_input = QLineEdit()
        search_input.setPlaceholderText("Search files…")
        search_input.setClearButtonEnabled(True)
        header_layout.addWidget(search_input, 1)

        # The filter and the count as a plain note (a badge read as a button)
        count = len(self._file_list)
        info_note = QLabel(f"{self._file_filter_pattern} · {count} file{'' if count == 1 else 's'}")
        info_note.setObjectName("Meta")
        info_note.setToolTip("The file filter pattern and the files it matches")
        header_layout.addWidget(info_note)

        layout.addLayout(header_layout)

        # File list: the names, each item keeping its place in the list
        file_list_widget = QListWidget()
        # A name too long for the window keeps its start and its end
        file_list_widget.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        file_list_widget.setTextElideMode(Qt.ElideMiddle)

        def add_item(index, path):
            item = QListWidgetItem(os.path.basename(path))
            item.setData(Qt.UserRole, index)
            item.setToolTip(os.path.basename(path))
            file_list_widget.addItem(item)

        original_items = list(enumerate(self._file_list))
        for i, path in original_items:
            add_item(i, path)

        # Search/filter function
        def filter_files(search_text):
            search_text = search_text.lower().strip()
            file_list_widget.clear()

            if not search_text:
                # Show all items
                for idx, path in original_items:
                    add_item(idx, path)
                # Restore selection
                if self._file_list_index >= 0:
                    file_list_widget.setCurrentRow(self._file_list_index)
            else:
                # Filter items
                for idx, path in original_items:
                    filename = os.path.basename(path).lower()
                    if search_text in filename:
                        add_item(idx, path)

        search_input.textChanged.connect(filter_files)

        # Highlight current file
        if self._file_list_index >= 0:
            file_list_widget.setCurrentRow(self._file_list_index)

        layout.addWidget(file_list_widget, stretch=1)

        # Store references for use in callbacks
        viewer = self

        def on_open():
            """Handle opening a selected file with proper error handling"""
            try:
                # Check if viewer is still valid
                if not viewer or not hasattr(viewer, "_file_list"):
                    dialog.close()
                    return

                # Get selected item
                current_item = file_list_widget.currentItem()
                if not current_item:
                    viewer.show_status_message("Please select a file first.")
                    return

                original_idx = current_item.data(Qt.UserRole)
                if original_idx is None or original_idx < 0 or original_idx >= len(viewer._file_list):
                    viewer.show_status_message("Invalid file selection.")
                    return

                new_path = viewer._file_list[original_idx]

                # A local file may have gone since the list was made
                if not viewer._is_remote_mode and not os.path.exists(new_path):
                    viewer.show_status_message(
                        f"File no longer exists: {os.path.basename(new_path)}"
                    )
                    return

                remote = viewer._is_remote_mode
                if viewer._load_file_index(original_idx):
                    # Clear search and refresh list to show current selection
                    try:
                        search_input.clear()
                        if remote:
                            file_list_widget.setCurrentRow(original_idx)
                    except RuntimeError:
                        # Dialog was closed during the download, that's okay
                        pass

            except RuntimeError:
                # Viewer was deleted
                dialog.close()
            except Exception as e:
                try:
                    viewer.show_status_message(f"Error loading file: {str(e)}")
                except Exception:
                    pass

        def on_double_click(item):
            on_open()

        def on_close():
            dialog.close()

        def on_dialog_destroyed():
            """Clean up reference when dialog is destroyed"""
            if getattr(viewer, "_playlist_dialog", None) == dialog:
                viewer._playlist_dialog = None

        file_list_widget.itemDoubleClicked.connect(on_double_click)
        box, _ = button_bar(primary=("Open", on_open), secondary=("Close", on_close))
        layout.addWidget(box)

        # Set up dialog for non-modal behavior
        dialog.setAttribute(Qt.WA_DeleteOnClose)
        dialog.destroyed.connect(on_dialog_destroyed)

        # Track dialog for garbage collection
        dialog.destroyed.connect(
            lambda: (
                self._open_dialogs.remove(dialog)
                if dialog in self._open_dialogs
                else None
            )
        )
        self._open_dialogs.append(dialog)

        # Show as non-modal
        dialog.show()
