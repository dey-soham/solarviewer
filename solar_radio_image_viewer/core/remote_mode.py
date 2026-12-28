"""
Main-window remote (SSH) mode: connection, browser, status, cache.
"""

import logging
import shutil
import threading
import time
import traceback
from pathlib import Path

from PyQt5.QtCore import QObject, QPoint, Qt, QThread, QTimer, pyqtSignal
from PyQt5.QtGui import QKeySequence
from PyQt5.QtWidgets import QMenu, QMessageBox

from ..processing import fits_io
from ..ui.activity import track_thread
from ..ui.background import Cancelled, run_in_thread
from ..ui.errors import OPEN_FAILED, ask, show_error, show_warning
from ..ui.previews import previews_folder
from .places import COMMANDS, menu_path

logger = logging.getLogger(__name__)

# The caches: walking them can take a while (many files, a slow disk), and
# clearing them longer, so these run on a thread. Nothing here touches Qt.


# Seconds the health check waits after its 1st, 2nd... failed try to
# connect again before the next (the last one from then on): a server
# that is down, or a laptop off the network, is not asked every 5 s
RECONNECT_WAITS = (10, 20, 40, 80, 160, 300)


def _wait_text(seconds):
    return f"{seconds} s" if seconds < 120 else f"{seconds // 60} min"


def _folder_size(folder, pattern="*"):
    """(bytes, files) in ``folder``, below it too, of names like ``pattern``."""
    size = count = 0
    if folder.exists():
        for f in folder.rglob(pattern):
            if f.is_file():
                size += f.stat().st_size
                count += 1
    return size, count


def _cache_root():
    return Path.home() / ".cache" / "solarviewer"


def _pieces_dir():
    return _cache_root() / "remote" / "pieces"


def _masks_dir():
    return _cache_root() / "dynspec_masks"


def _sunpy_dirs():
    """SunPy's own folders, ~/sunpy and ~/.sunpy (but for a checkout of its
    source, which is not a cache)."""
    folders = [Path.home() / "sunpy", Path.home() / ".sunpy"]
    return [folder for folder in folders if not (folder / ".git").exists()]


def _legacy_dir():
    return Path.home() / ".solarviewer_cache"


def _helioviewer_dir():
    """The pictures and FITS files Images of the Sun (Helioviewer) keeps (under ``$XDG_CACHE_HOME`` when that is set)."""
    from .. import helioviewer_api

    return helioviewer_api.cache_root()


# The caches, in the order their window lists them: name, and what each holds
_CACHES = {
    "remote": ("Server files", "Images and other files opened from servers over SSH."),
    "pieces": ("Dynamic spectrum slices", "Parts of dynamic spectra read from servers."),
    "masks": ("Dynamic spectrum masks", "The masks drawn on dynamic spectra. Clearing forgets them."),
    "noaa": ("Solar activity", "Events, active regions, conditions and spectrographs."),
    "helioviewer": ("Helioviewer frames", "What Images of the Sun (Helioviewer) has shown, kept to 2 GB."),
    "previews": ("Previews", "The small pictures of the recent files on the start page."),
    "unpacked": ("Unpacked images", "Copies of compressed images to read them from, kept to 2 GB."),
    "other": (
        "Other downloads",
        "Calibration tables for LASCO and SECCHI images, time tables, and answers of web services.",
    ),
    "sunpy": (
        "SunPy's data",
        "Everything in SunPy's own folders: AIA pointing tables, .nc files, and what was downloaded "
        "with SunPy outside SolarViewer.",
    ),
    "old": ("Old cache", "That of SolarViewer's earlier versions."),
}


def _inside(folder):
    return list(folder.iterdir()) if folder.is_dir() else []


def _cache_paths(key):
    """The files and folders that are the cache ``key``. Between them the
    caches have all there is in the main cache folder."""
    root = _cache_root()
    remote = root / "remote"
    if key == "remote":
        # (all but the slices, and the cache's list of what it has)
        return [path for path in _inside(remote) if path.name not in ("pieces", "cache_metadata.json")]
    if key == "other":
        listed = {remote, _masks_dir(), root / "noaa_events", _helioviewer_dir(), previews_folder()}
        return [path for path in _inside(root) if path not in listed]
    return {
        "pieces": [_pieces_dir()],
        "masks": [_masks_dir()],
        "noaa": [root / "noaa_events"],
        "helioviewer": [_helioviewer_dir()],
        "previews": [previews_folder()],
        "unpacked": [Path(fits_io.CACHE_DIR)],
        "sunpy": _sunpy_dirs(),
        "old": [_legacy_dir()],
    }[key]


def _cache_place(key):
    """Where the cache ``key`` is, for its tooltip."""
    if key in ("remote", "other"):
        folders = [_cache_root() / ("remote" if key == "remote" else "")]
    else:
        folders = [path for path in _cache_paths(key) if path.exists()]
    return " and ".join(str(folder) for folder in folders)


def _measure_caches():
    """[(key, bytes, files)] of the caches that hold something."""
    measured = []
    for key in _CACHES:
        size = count = 0
        try:
            for path in _cache_paths(key):
                found = _folder_size(path) if path.is_dir() else (path.stat().st_size, 1) if path.exists() else (0, 0)
                size += found[0]
                count += found[1]
        except OSError as e:
            logger.warning(f"Could not measure all of the {key} cache: {e}")
        if size:
            measured.append((key, size, count))
    return measured


def _sunpy_folders_text(format_size):
    """The SunPy folders that clearing deletes, a line each with what is
    in it ("" if there are none), for the question asked first."""
    lines = []
    for folder in _sunpy_dirs():
        if not folder.exists():
            continue
        try:
            size, count = _folder_size(folder)
            held = f"{format_size(size)}, {count:,} file{'s' * (count != 1)}"
        except OSError:
            held = "size unknown"
        lines.append(f"• {folder}  ({held})")
    return "\n".join(lines)


def _clear_cache(key, remote_cache, keep=()):
    """Clear the cache ``key``, but the copies ``keep`` of servers' files;
    True if that went well."""
    try:
        if key == "remote":
            remote_cache.clear_cache(keep)
        else:
            for path in _cache_paths(key):
                # (a link to a folder elsewhere stays, and what is in there goes)
                for item in _inside(path) if path.is_symlink() else [path]:
                    if item.is_dir() and not item.is_symlink():
                        shutil.rmtree(item)
                    elif item.exists() or item.is_symlink():
                        item.unlink()
        return True
    except Exception as e:
        logger.error(f"Error clearing the {key} cache: {e}")
        return False


def _total_cache_size():
    """Bytes in all the caches."""
    return sum(size for _key, size, _files in _measure_caches())


def _disconnect(connection):
    """Close ``connection``, on a thread: closing waits on the network."""
    try:
        connection.disconnect()
    except Exception as e:
        logger.warning(f"Error disconnecting: {e}")


class _Measured(QObject):
    """Brings the size found on a thread back to who asked for it, ``asker``, if
    that is still there."""

    done = pyqtSignal(object)  # bytes (Qt's int stops at 2 GB), or None

    def __init__(self, asker):
        super().__init__(asker)
        self.done.connect(self.deleteLater)


# A silent server is given this long (s) to answer a health check's ping
PING_LIMIT = 10


class _ConnectionThread(QThread):
    """Asks something of ``connection`` that may wait on the network:
    ``done(ok)`` with the answer. Kept until it has ended (a QThread dropped
    while it runs aborts the application)."""

    done = pyqtSignal(bool)
    _running: set = set()

    def __init__(self, connection):
        super().__init__()
        self.connection = connection
        self.since = time.monotonic()
        self.finished.connect(lambda: self._running.discard(self))

    def start(self):
        self._running.add(self)
        super().start()

    def ask(self):
        raise NotImplementedError

    def run(self):
        try:
            ok = self.ask()
        except Exception as e:
            logger.warning(f"[SSH] {type(self).__name__.strip('_')}: {e}")
            ok = False
        self.done.emit(bool(ok))


class _Ping(_ConnectionThread):
    given_up = False  # whether the connection was closed under it

    def ask(self):
        # Quick passive check first
        transport = self.connection.transport if self.connection.is_connected() else None
        if transport is None or not transport.is_active():
            return False
        # A request the server answers itself, as ssh's ServerAliveInterval
        # sends: the answer shows the connection alive, and nothing is
        # started there. (An SFTP channel starts a process, which a busy
        # login node can take longer than PING_LIMIT to do.)
        transport.global_request("keepalive@openssh.com", wait=True)
        return transport.is_active()


class _Reconnect(_ConnectionThread):
    task = None  # the Activity that says so

    def ask(self):
        return self.connection.ensure_connected()


class RemoteModeMixin:
    """SSH connection, remote file browser, status indicator, health check and
    cache manager.

    Lives in core/ rather than remote/ so importing it doesn't pull in paramiko
    at startup.

    Mixed into :class:`SolarRadioImageViewerApp`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``all_panes``, ``browse_remote_act``,
    ``banner``, ``connect_remote_act``, ``create_there_act``,
    ``disconnect_remote_act``, ``_open_dialogs``, ``other_server_act``,
    ``open_waiting_images``, ``reconnect_remote_act``, ``refresh_welcome``,
    ``remote_cache``, ``remote_connection``,
    ``remote_status_btn``, ``statusBar``, ``tab_widget``
    """

    _ping = None  # the last health check of the connection (a _Ping)
    _reconnect_thread = None  # the _Reconnect making the connection again now
    _reconnect_failures = 0  # in a row
    _reconnect_not_before = 0.0  # (time.monotonic(): see RECONNECT_WAITS)
    _shown_state = ""  # the connection's state the window shows
    # Of the banner that says that a connection is lost: which one, what it said of
    # it last ("lost" or "refused"), and whether the user closed it
    _told_lost, _told_state, _loss_closed = None, "", False

    def show_remote_connection_dialog(self, address="", then_open=False):
        """The window that connects to a server, with that at ``address`` ("me@server")
        in it; once connected it has the server's files shown, if it is ``then_open``.
        Gives the window (None if it could not be opened, as is said)."""
        try:
            from PyQt5.QtCore import Qt

            from ..remote import ConnectionDialog

            # Check if dialog is already open
            for dialog in self._open_dialogs:
                if isinstance(dialog, ConnectionDialog):
                    dialog.then_open = then_open
                    dialog.raise_()
                    dialog.activateWindow()
                    return dialog

            dialog = ConnectionDialog(self)
            dialog.then_open = then_open
            dialog.connectionEstablished.connect(self._on_remote_connected)
            dialog.connectionEstablished.connect(
                lambda: QTimer.singleShot(0, self.show_remote_file_browser) if dialog.then_open else None)
            if address:
                dialog.show_address(address)

            # Clean up when closed
            dialog.setAttribute(Qt.WA_DeleteOnClose)
            dialog.setModal(
                False
            )  # Override default modality set in ConnectionDialog.__init__
            dialog.destroyed.connect(
                lambda: (
                    self._open_dialogs.remove(dialog)
                    if dialog in self._open_dialogs
                    else None
                )
            )

            self._open_dialogs.append(dialog)
            dialog.show()
            return dialog

        except ImportError as e:
            show_error(
                self,
                "Could not open the connection dialog",
                "Connecting to a server needs the Python package paramiko. Install it with:\n\n"
                "pip install paramiko",
                str(e),
            )
        except Exception:
            show_error(
                self,
                "Could not open the connection dialog",
                OPEN_FAILED,
                traceback.format_exc(),
            )

    def _on_remote_connected(self, connection):
        """``connection`` is the window's from now on, in place of any
        other."""
        self._drop_connection(unless=connection)
        self.remote_connection = connection
        self._open_remote_cache()
        self._show_connection_state()

        # Start periodic health check
        self._start_connection_health_timer()
        self.statusBar().showMessage(f"Connected to {connection.connection_info}", 8000)

    def _open_remote_cache(self):
        """The copies of servers' files, those the tabs show marked as in use."""
        if self.remote_cache is None:
            from ..remote import RemoteFileCache

            self.remote_cache = RemoteFileCache(in_use=self._copies_in_use)
        return self.remote_cache

    def _copies_in_use(self):
        """The copies of servers' files that are on screen, as images, as
        contours, in a composite or as what an image is less: read again when
        something about them changes, they stay when the cache is cleared."""
        shown = set()
        for pane in self.all_panes():
            shown.update((pane.source_path(), pane.base_chosen()[0]))
            shown.update(layer.get("external_image") for layer in pane.contour_layers)
            if pane.composite is not None:
                shown.update(image.path for image in (*pane.composite.layers, *pane.composite.pictures))
            if pane.compared is not None:
                shown.add(pane.compared.other.path)
        sources = [self.remote_cache.remote_source(path) for path in shown if path]
        return {self.remote_cache.copy_of(*source) for source in sources if source} - {None}

    def open_from_server(self):
        """The files of the server that is connected, or was (the connection can be made
        again from there); else the window to connect to one, and its files then."""
        if self.remote_connection is None:
            self.show_remote_connection_dialog(then_open=True)
        else:
            self.show_remote_file_browser()

    def show_remote_file_browser(self):
        """The server's files, to open one in the active pane."""
        if self.remote_connection is not None:
            self.tab_widget.currentWidget()._select_remote_file(self)

    def _drop_connection(self, unless=None):
        """Let go of the window's connection (but not of ``unless``), and of
        what waits on it. Closing it waits on the network: on a thread."""
        self._stop_connection_health_timer()
        connection = self.remote_connection
        if connection is None or connection is unless:
            return
        self.remote_connection = None
        self._ping = None
        if self._reconnect_thread is not None:
            self._reconnect_thread.task.finish()
            self._reconnect_thread = None
        threading.Thread(target=_disconnect, args=(connection,), daemon=True).start()

    def disconnect_remote(self):
        """Disconnect from the server."""
        connection = self.remote_connection
        if connection is None:
            return
        server = self._host()
        if connection.transferring and not ask(
            self,
            f"Disconnect from {server}?",
            "Files are being fetched from it, or sent to it. Disconnecting stops that, and a "
            "video being made of them.",
            "Disconnect",
        ):
            return
        self._drop_connection()
        self._show_connection_state()
        self.statusBar().showMessage(f"Disconnected from {server}", 3000)

    def reconnect_remote(self):
        """Make the lost connection again, now. A login the server refused is
        not repeated: the connection dialog says why, and asks for it again."""
        if not self.remote_connection.login_refused:
            self._reconnect_in_background()
            return
        dialog = self.show_remote_connection_dialog()
        if dialog is not None:
            dialog.sign_in_again(self.remote_connection)

    def _connection_state(self):
        """"" with no connection, else "connected", "lost", "refused" (lost,
        and the server refused the login when it was made again) or, while it
        is being made again, "reconnecting"."""
        connection = self.remote_connection
        if connection is None:
            return ""
        if self._reconnect_thread is not None:
            return "reconnecting"
        if connection.is_connected():
            return "connected"
        return "refused" if connection.login_refused else "lost"

    def _host(self):
        """The server as the window names it, "lofar4.example.org" (with its port
        if that is not 22); who is signed in there is in the tooltips."""
        from ..remote.file_cache import server_name

        return server_name(self.remote_connection)

    def _show_connection_state(self):
        """The File menu, the status line, the banner and the tabs follow the
        connection."""
        state = self._shown_state = self._connection_state()
        server = self._host() if state else ""
        name = self.remote_connection.username if state else ""
        connected, away = state == "connected", state not in ("", "connected")

        # (with a server, what can be done with it stands in the place of Connect;
        # while it cannot be reached, another can be connected to)
        self.connect_remote_act.setVisible(not connected)
        self.server_menu.setTitle(f"Server ({server})" if state else "Server")
        for action in self.server_menu.actions():
            action.setVisible(bool(state))
        self.server_menu.menuAction().setVisible(bool(state))
        self.browse_remote_act.setText(f"Open from {server}…" if state else COMMANDS["open from server"].name)
        # (one key for the server's files, over the window that connects to it if there is none)
        for action, now in ((self.connect_remote_act, not state), (self.browse_remote_act, state)):
            action.setShortcuts([QKeySequence(key) for key in COMMANDS["connect"].keys] if now else [])
        self.create_there_act.setVisible(connected)
        self.other_server_act.setVisible(connected)  # (else "Connect to a server…" is there)
        self.reconnect_remote_act.setVisible(away)
        self.reconnect_remote_act.setEnabled(state != "reconnecting")
        self.reconnect_remote_act.setText(
            {"refused": f"Sign in to {server} again…", "reconnecting": f"Connecting to {server} again…"}.get(
                state, f"Connect to {server} again"
            )
        )

        # (the status line has nothing to say of a server while there is none)
        button = self.remote_status_btn
        text, tip = {
            "": ("", ""),
            "connected": (server, f"Signed in to {server}{f' as {name}' if name else ''}. Click for what can be done there"),
            "lost": ("Connection lost", f"The connection to {server} is lost. It is tried again now and then"),
            "refused": ("Not signed in", f"{server} did not accept the sign-in. Click to sign in again"),
            "reconnecting": ("Connecting again…", f"The connection to {server} was lost, and is being made again"),
        }[state]
        button.setText(text)
        button.setToolTip(tip)
        button.set_on(connected, lost=state in ("lost", "refused"))
        button.setVisible(bool(state))
        if away and self.statusBar().currentMessage().startswith("Connected to"):
            self.statusBar().clearMessage()  # (it is so no longer)
        self._tell_of_loss(state, server)

        for pane in self.all_panes():
            pane.follow_server()
        self.refresh_welcome()
        if connected:
            QTimer.singleShot(0, self.open_waiting_images)

    def _tell_of_loss(self, state, server):
        """The banner says that the connection is lost, once it could not be made
        again at the first try, with the way out; it follows what is done about
        it. Closed by the user, it does not come again for the same loss."""
        connection, banner = self.remote_connection, self.banner
        if state in ("", "connected"):
            if self._told_lost is not None:
                self._told_lost = None
                banner.hide()
            return
        if self._told_lost is not connection:
            if state == "reconnecting":
                return
            self._told_lost, self._told_state, self._loss_closed = connection, "", False
        if self._loss_closed and not (state == "refused" and self._told_state != "refused"):
            return
        self._loss_closed = False
        if state == "reconnecting":
            banner.say(f"Connecting to {server} again…", "warning")
            return
        self._told_state = state
        if state == "refused":
            banner.say(
                f"{server} did not accept the sign-in when the connection was made again. "
                "What is open stays open; sign in again to open more.",
                "error", ("Sign in again…", self.reconnect_remote),
            )
            return
        wait = max(0, self._reconnect_not_before - time.monotonic())
        again = f" It is tried again in {_wait_text(round(wait))}." if wait >= 1 else ""
        banner.say(
            f"The connection to {server} is lost. What is open stays open.{again}",
            "warning", ("Connect again", self.reconnect_remote),
        )

    def _loss_was_read(self):
        """The user closed the banner."""
        self._loss_closed = True

    def _on_remote_status_clicked(self):
        """The server in the status line: a menu over it, of what can be done
        with it now, as File > Server has it."""
        menu = QMenu(self)
        menu.setAttribute(Qt.WA_DeleteOnClose)
        menu.setToolTipsVisible(True)
        menu.addActions([action for action in self.server_menu.actions() if action.isVisible()])
        corner = self.remote_status_btn.mapToGlobal(QPoint(self.remote_status_btn.width(), 0))
        menu.popup(corner - QPoint(menu.sizeHint().width(), menu.sizeHint().height()))

    def _start_connection_health_timer(self):
        """Start a timer to periodically check connection health."""
        if not hasattr(self, "_health_check_timer"):
            from PyQt5.QtCore import QTimer

            self._health_check_timer = QTimer(self)  # Parent to self
            self._health_check_timer.timeout.connect(self._check_connection_health)

        # (a new connection: nothing has failed yet)
        self._reconnect_failures = 0
        self._reconnect_not_before = 0.0
        # Check every 5 seconds
        self._health_check_timer.start(5000)

    def _stop_connection_health_timer(self):
        """Stop the connection health check timer."""
        if hasattr(self, "_health_check_timer"):
            self._health_check_timer.stop()

    def show_cache_manager(self):
        """What SolarViewer keeps on this computer, to clear what the user ticks."""
        from ..dialogs.cache_manager import CacheDialog

        # Check if dialog is already open
        if hasattr(self, "_cache_manager_dialog") and self._cache_manager_dialog:
            self._cache_manager_dialog.raise_()
            self._cache_manager_dialog.activateWindow()
            return

        # Calculate cache sizes
        self._open_remote_cache()
        try:
            measured = run_in_thread(self, "Measuring the caches…", _measure_caches)
        except Cancelled:
            self.statusBar().showMessage("Cancelled", 3000)
            return

        dialog = CacheDialog(
            [(key, *_CACHES[key], _cache_place(key), size, files) for key, size, files in measured],
            self._format_size,
            self,
        )
        self._cache_manager_dialog = dialog  # Keep reference
        dialog.setAttribute(Qt.WA_DeleteOnClose)
        dialog.finished.connect(lambda: setattr(self, "_cache_manager_dialog", None))
        dialog.clearRequested.connect(self._clear_caches)
        dialog.show()  # Non-modal
        dialog.raise_()
        dialog.activateWindow()

    def _may_clear(self, keys):
        """Those of the caches ``keys`` that the user wants cleared, once told
        what cannot be fetched again. None at all: they thought better of it."""
        dialog = self._cache_manager_dialog
        if set(keys) - {"masks", "sunpy"} and not ask(
            dialog,
            "Clear the selected caches?",
            "What they hold is deleted from this computer. It is fetched or made again when it is needed.",
            "Clear",
        ):
            return []
        if "masks" in keys and not ask(
            dialog,
            "Forget the masks?",
            "The masks drawn on every dynamic spectrum are lost. Clean > Save masks… in the dynamic "
            "spectrum viewer keeps those of a spectrum in a file.",
            "Forget them",
            "Keep them",
            QMessageBox.Warning,
        ):
            keys = [key for key in keys if key != "masks"]
        # These are SunPy's folders, not SolarViewer's alone: say which, and
        # what else is in them
        if "sunpy" in keys and not ask(
            dialog,
            "Delete SunPy's folders?",
            f"{_sunpy_folders_text(self._format_size)}\n\n"
            "They are SunPy's own. What was downloaded with SunPy outside SolarViewer (Fido, sample "
            "data) is kept there too, and goes with them.",
            "Delete them",
            "Keep them",
            QMessageBox.Warning,
        ):
            keys = [key for key in keys if key != "sunpy"]
        return keys

    def _clear_caches(self, selected_keys):
        """Clear the caches ticked in their window, and close it."""
        dialog = self._cache_manager_dialog
        selected_keys = self._may_clear(selected_keys)
        if not selected_keys:
            return

        cleared = []
        try:
            for number, key in enumerate(selected_keys, 1):
                name = _CACHES[key][0]
                clearing = f"Clearing {name} ({number} of {len(selected_keys)})…"
                keep = self._copies_in_use() if key == "remote" else ()
                if run_in_thread(dialog, clearing, _clear_cache, key, self.remote_cache, keep):
                    cleared.append(f"{name} (but for {len(keep)} on screen)" if keep else name)
        except Cancelled:
            # A deletion under way cannot be stopped; the rest is spared
            self.statusBar().showMessage(
                f"Stopped: {name} is still being cleared, the caches after it are kept",
                8000,
            )
            self._measure_again()
            dialog.reject()
            return

        if "remote" in selected_keys:
            from ..remote.server_files import forget_listings

            forget_listings()

        self._measure_again()
        self.refresh_welcome()
        if cleared:
            self.statusBar().showMessage(f"Cleared: {', '.join(cleared)}", 8000)
        left = [_CACHES[key][0] for key in selected_keys if not any(c.startswith(_CACHES[key][0]) for c in cleared)]
        dialog.accept()
        if left:
            show_warning(
                self,
                "Not everything could be cleared",
                f"Some of it is left: {', '.join(left)}. Close the windows that use it and try again. "
                f"{menu_path('messages')} says what stood in the way.",
            )

    def _format_size(self, size_bytes: int) -> str:
        """Format bytes to human readable string."""
        if size_bytes == 0:
            return "0 B"

        power = 1024
        n = 0
        power_labels = {0: "", 1: "K", 2: "M", 3: "G", 4: "T"}
        while size_bytes >= power:
            size_bytes /= power
            n += 1

        return f"{size_bytes:.1f} {power_labels[n]}B"

    def measure_caches(self, tell):
        """``tell``, a method of a QObject, is called with the size of all that
        is kept on this computer ("4.6 KB"), once it is known: many files take a
        while, on a thread. With "" if they cannot be measured."""

        def measure():
            try:
                size = self._format_size(_total_cache_size())
            except Exception as e:
                logger.warning(f"The size of what is kept could not be measured: {e}")
                size = ""
            try:
                measured.done.emit(size)
            except RuntimeError:
                pass  # (who asked has gone)

        measured = _Measured(tell.__self__)
        measured.done.connect(tell)
        threading.Thread(target=measure, name="cache-size", daemon=True).start()

    def _measure_again(self):
        """Something was cleared: the preferences say so, if they are open."""
        for dialog in self._open_dialogs:
            if hasattr(dialog, "measure_space"):
                dialog.measure_space()

    def _check_connection_health(self):
        """Ask the server for a sign of life; if there is none, connect again."""
        connection = self.remote_connection
        if connection is None or self._reconnect_thread is not None:
            return

        # A download receiving data shows the connection alive. (A ping would
        # wait behind its data: over a slow link longer than PING_LIMIT, and
        # closing the connection then would end the download.)
        if connection.is_connected() and connection.receiving():
            return

        ping = self._ping
        if ping is not None and ping.isRunning():
            if time.monotonic() - ping.since > PING_LIMIT and not ping.given_up:
                # Closing the connection ends whatever waits on it, the ping
                # too, which then reports it lost and a reconnect follows.
                # (Never terminate() the thread: killed while waiting on a
                # Python lock, it leaves the lock pointing at its dead stack,
                # and the next release of that lock crashes.)
                ping.given_up = True
                connection.mark_lost()
                self.statusBar().showMessage(f"{self._host()} does not answer any more", 10000)
                self._show_connection_state()
            return

        def on_answer(alive):
            if connection is not self.remote_connection:
                return  # (another server was connected meanwhile: this one was closed)
            if alive:
                self._reconnect_failures = 0
                self._reconnect_not_before = 0.0
            elif self._may_reconnect(connection):
                logger.warning("[SSH] Health check: Connection lost, attempting reconnect...")
                self._reconnect_in_background()
            # (another window may have made it again, or found it lost)
            if self._connection_state() != self._shown_state:
                self._show_connection_state()

        self._ping = _Ping(connection)
        self._ping.done.connect(on_answer)
        self._ping.start()

    def _may_reconnect(self, connection):
        """Whether the health check may connect again by itself now: not
        once the server has refused the login (only the user can log in
        again, and a login repeated every few seconds locks an account on
        a shared server), and after a failed try only once its wait is
        over (RECONNECT_WAITS)."""
        if connection.login_refused:
            return False
        return time.monotonic() >= self._reconnect_not_before

    def _reconnect_in_background(self):
        """Connect again to the server, in a thread: it can take as long as
        the connection's timeout, too long for the window to wait."""
        connection = self.remote_connection
        if connection is None or self._reconnect_thread is not None:
            return
        server = self._host()
        thread = _Reconnect(connection)

        def on_done(ok):
            if connection is not self.remote_connection:
                # (disconnected meanwhile, or another server connected to)
                threading.Thread(target=_disconnect, args=(connection,), daemon=True).start()
                return
            self._reconnect_thread = None
            if ok:
                logger.info("[SSH] Health check: Reconnected successfully")
                self._reconnect_failures = 0
                self._reconnect_not_before = 0.0
                self.statusBar().showMessage(f"Connected to {server} again", 5000)
            elif connection.login_refused:
                logger.warning("[SSH] Health check: the server refused the login; not trying again")
            else:
                self._reconnect_failures += 1
                wait = RECONNECT_WAITS[min(self._reconnect_failures, len(RECONNECT_WAITS)) - 1]
                self._reconnect_not_before = time.monotonic() + wait
                logger.warning(f"[SSH] Health check: Reconnect failed; next try in {wait} s")
            self._show_connection_state()

        thread.done.connect(on_done)
        if self._reconnect_failures:
            self.statusBar().clearMessage()  # (when the next try would be: now)
        self._reconnect_thread = thread
        thread.task = track_thread(thread, f"Connecting to {server} again…", self)
        self._show_connection_state()
        thread.start()
