"""
Messages to the main window from SolarViewer's tools, which run as separate
processes (e.g. the dynamic spectrum viewer), over a local socket. A tool
learns the socket's name from SOLARVIEWER_LINK in its environment.

Messages are JSON lines. From a tool: {"hello": "<tool>", "pid": n} as it
starts, keeping its socket open for what follows; {"show_time": "<UTC ISO
time>", "freq_mhz": f} shows, in the current tab, the image nearest that
time (of those, the one nearest frequency ``f``, if given): of the cube it
shows, if that has times about then, of its folder, or of the frequency folder
beside it nearest ``f`` (pipelines writing final_images/FREQ_*MHz/), a cube
at its channel nearest that, and brings this window to the front; not so with
"passing": true, one of many as a time is dragged along, or false, where it is
let go. {"open_image": path} opens an image here, {"open_spectrum": path} a
dynamic spectrum in the dynamic spectrum viewer, {"start_tool":
"create_dynamic_spectra"} starts that tool, and {"open_window": "light curves"}
opens Light curves and spectra. To a tool that said hello:
{"open": path, "raise": true} (the dynamic spectrum viewer), {"raise": true},
{"theme": "light"}, {"close": true} (all of them), and to the dynamic spectrum
viewer {"images": [{"time": "<UTC ISO time>", "freq_mhz": f, "bandwidth_mhz":
b, "exposure_s": s, "letter": "A"}, ...]}: the images on screen here, the
active pane's first (on_screen.py), whenever they change, at most ten times a
second, and {"no_image": "<why>"}, where none is shown for the time it asked
for (as all are of another day, say), with "" once one is again. {"waits": true}
goes to the tool whose image waits as a window here asks the user something,
{"waits": false} to it once that is over. What an end does not know of a message
it leaves alone.
"""

import functools
import itertools
import json
import os
import posixpath
import time
from contextlib import suppress
from datetime import datetime, timedelta
from typing import NamedTuple

import numpy as np
from PyQt5 import sip
from PyQt5.QtCore import QObject, QThread, QTimer, pyqtSignal
from PyQt5.QtNetwork import QLocalServer, QLocalSocket

from ..processing.companions import frequency_folders, images_in, list_folder, name_frequency
from ..processing.composite_words import offset_text
from ..processing.fits_io import is_casa_image
from ..processing.image_meta import casa_header, exposure_time, image_header
from ..processing.temp_files import socket_folder
from ..ui.activity import track_thread
from ..ui.busy import AGAIN_MS, is_asking, is_busy, is_free
from ..ui.geometry import bring_forward
from ..utils.reasons import why_failed
from .external_tools import SPECTRUM_MAKER, SPECTRUM_VIEWER
from .image_of_time import FAR, ROUNDED, by_headers, by_names
from .on_screen import images_on_screen

ENV = "SOLARVIEWER_LINK"
LIGHT_CURVES = "light curves"  # (as the command is called in places.py)
_link_numbers = itertools.count(1)

TELL_S = 0.1  # the spectrum viewer is told of the images on screen that often at most

REST_MS = 1000  # a time dragged along in a tool that has not moved for this long: its image is opened
SERVER_LISTING_S = 60  # how long the listing of a server's folder serves (each takes a round trip or more)


class _Times(QThread):
    """Observation times of a tab's files, read in the background. Kept until
    it has ended, whatever becomes of its window: it has said ``done`` a
    moment before, and Qt ends the application when a thread's object goes
    while it runs."""

    done = pyqtSignal(object)
    progress = pyqtSignal(int, int)  # done, total
    _running: set = set()

    def __init__(self, work):
        super().__init__()
        self._work = work
        self.finished.connect(lambda: _Times._running.discard(self))

    def start(self):
        _Times._running.add(self)
        super().start()

    def run(self):
        try:
            self.done.emit(self._work(self.progress.emit))
        except Exception as e:
            self.done.emit(e)


def _header_of(path):
    """The FITS header of the image ``path`` on this computer, read without
    unpacking or exporting it; None if it cannot be read."""
    from astropy.io import fits

    try:
        return fits.Header.fromstring(casa_header(path)) if is_casa_image(path) else image_header(path)
    except Exception:
        return None


class _Tool(NamedTuple):
    """A window of a tool, from its hello on."""

    name: str
    pid: int  # its process
    socket: QLocalSocket


class ToolLink(QObject):
    """The main window's end: a local server the tools send messages to."""

    def __init__(self, main_window):
        super().__init__(main_window)
        self.main_window = main_window
        # One name per window: a process may make more than one
        self.name = f"solarviewer-{os.getpid()}-{next(_link_numbers)}"
        if os.name == "posix":  # (by its name alone Qt would look for it in TMPDIR, however long that is)
            self.name = os.path.join(socket_folder(), self.name)
        self._times = {}  # (remote, folder files) -> the Images, of the last few
        self._listings = {}  # (what lists it, remote, folder) -> (stamp, listing)
        self._request = 0  # the latest request (earlier ones are dropped)
        self._asker = None  # the socket of the tool it came from
        self._refused = ""  # why no image was shown for the time asked for last, "" if one was
        self._told_to_wait = []  # the sockets of the tools that know that their image waits (_is_free)
        self._looking = None  # the request of a time dragged along whose image is looked for
        self._waits = None  # the last time it was dragged to since then, which is asked for after that
        self._until_listed = None  # (the tab whose folder on a server is being listed, the last time asked for)
        self._showing = False  # an image is being opened for one, waiting in an event loop
        self._dragged = None  # the pane and the step a time dragged along in a tool is at
        self._rests = QTimer(self, singleShot=True, interval=REST_MS)
        self._rests.timeout.connect(self._let_go)
        self._remote_files = None
        self._tools = []  # the _Tool of each window there, the latest last
        self._starting = {}  # tool name -> until when a launched one may say hello
        self._held = {}  # tool name -> message for it once it says hello
        self._told, self._told_at = None, 0.0  # the images last told of, and when
        self._telling = QTimer(self)
        self._telling.setSingleShot(True)
        self._telling.timeout.connect(self._tell_images)
        QLocalServer.removeServer(self.name)  # left by a crashed run
        self.server = QLocalServer(self)
        self.server.setSocketOptions(QLocalServer.UserAccessOption)  # (nobody else on this computer)
        if not self.server.listen(self.name):
            raise OSError(self.server.errorString())
        self.server.newConnection.connect(self._accept)

    def _accept(self):
        while self.server.hasPendingConnections():
            socket = self.server.nextPendingConnection()
            # Made by Qt and held by its own handlers alone, it would go in
            # Python's next garbage collection, before the tool says hello
            socket.setParent(self)
            # (to methods of this object, not lambdas: Qt drops those when it
            # goes, which closes the sockets that are left)
            socket.readyRead.connect(self._hear)
            socket.disconnected.connect(self._gone)
            socket.disconnected.connect(socket.deleteLater)
            if socket.bytesAvailable():
                self._read(socket)  # sent before this end was listening

    def _hear(self):
        self._read(self.sender())

    def _gone(self):
        socket = self.sender()
        self._tools = [held for held in self._tools if held.socket is not socket]

    # ---------- Tools that stay connected ----------

    def note_launch(self, tool, path=None, seconds=20):
        """A ``tool`` was just started (opening ``path``): for ``seconds`` a
        message for it is held until it says hello, rather than starting
        another."""
        self._starting[tool] = (time.monotonic() + seconds, path)

    def launch_failed(self, tool):
        """The ``tool`` just started has ended instead: nothing is held for
        it any more, and the next message starts another."""
        self._starting.pop(tool, None)
        self._held.pop(tool, None)

    def _sockets(self, tool=None):
        """The sockets of ``tool``'s windows (of every tool's), the latest last."""
        return [
            held.socket
            for held in self._tools
            if tool in (None, held.name) and not sip.isdeleted(held.socket) and held.socket.isValid()
        ]

    def has(self, tool):
        """Whether ``tool`` is connected (it said hello and is still there)."""
        return bool(self._sockets(tool))

    def heard(self, pid):
        """Whether the tool whose process is ``pid`` is connected."""
        return any(held.pid == pid for held in self._tools)

    def send(self, tool, message):
        """Send ``message`` to ``tool`` (its latest window, if it has
        several); False if it is not connected."""
        sockets = self._sockets(tool)
        return bool(sockets) and self._write(sockets[-1], message)

    @staticmethod
    def _write(socket, message):
        written = socket.write((json.dumps(message) + "\n").encode())
        socket.flush()  # as much as goes at once: the event loop sends the rest
        return written != -1

    def deliver(self, tool, message):
        """Send ``message`` to ``tool``, or hold it for one just started;
        False if neither: the tool must be started (with the message)."""
        if self.send(tool, message):
            return True
        until, path = self._starting.get(tool, (0, None))
        if time.monotonic() < until:
            if message.get("open") != path:  # (that one it opens as it starts)
                self._held[tool] = message
            return True
        return False

    def broadcast(self, message):
        """Send ``message`` to every window of every tool."""
        for socket in self._sockets():
            self._write(socket, message)

    def close_tools(self):
        """Close the tools' windows (the main window is closing)."""
        self.broadcast({"close": True})
        # The event loop will not send it: a moment for that
        for socket in self._sockets():
            socket.waitForBytesWritten(200)

    def _hello(self, tool, pid, socket):
        self._tools.append(_Tool(tool, pid, socket))
        self._starting.pop(tool, None)
        held = self._held.pop(tool, None)
        if held is not None:
            self._write(socket, held)
        if tool == SPECTRUM_VIEWER:
            self._told = None  # (it knows of none yet)
            self.images_changed()

    # ---------- The images on screen ----------

    def images_changed(self):
        """Other images may be on screen (another file, pane or tab, or none
        any more): the dynamic spectrum viewers are told once this is done
        with, and not before TELL_S after the last time."""
        if not self._telling.isActive() and self.has(SPECTRUM_VIEWER):
            since = time.monotonic() - self._told_at
            self._telling.start(max(0, round(1000 * (TELL_S - since))))

    def _tell_images(self):
        pane = self.main_window.tab_widget.currentWidget()
        images = images_on_screen(pane.page) if pane is not None else []
        if images == self._told:
            return
        self._told, self._told_at = images, time.monotonic()
        for socket in self._sockets(SPECTRUM_VIEWER):
            self._write(socket, {"images": images})

    def _read(self, socket):
        messages = []
        while not sip.isdeleted(socket) and socket.canReadLine():
            try:
                message = json.loads(bytes(socket.readLine()).decode())
            except ValueError:
                continue
            if isinstance(message, dict):
                messages.append(message)
        # Handled once back in the event loop: showing an image may fetch it
        # (with a progress dialog running events), during which this socket
        # is deleted when the tool disconnects
        times = [message for message in messages if "show_time" in message]
        for message in messages:
            if "hello" in message:
                self._hello(str(message["hello"]), message.get("pid"), socket)
            if times and message is times[-1]:  # (those before it are of no use any more)
                self._asker = socket
                QTimer.singleShot(
                    0, lambda m=message: self.show_time(m["show_time"], m.get("freq_mhz"), m.get("passing"))
                )
            if "open_image" in message:
                QTimer.singleShot(
                    0, lambda m=message: self._open_image(str(m["open_image"]), socket)
                )
            if "open_spectrum" in message:
                QTimer.singleShot(
                    0, lambda m=message: self.main_window.open_spectrum(str(m["open_spectrum"]))
                )
            if message.get("start_tool") == SPECTRUM_MAKER:
                QTimer.singleShot(0, lambda: self.main_window._launch_pipeline_tool(SPECTRUM_MAKER))
            if message.get("open_window") == LIGHT_CURVES:
                QTimer.singleShot(0, lambda: self._open_light_curves(socket))

    def _is_free(self, asker):
        """Whether what a tool asks for can be shown now (ui.busy.is_free): not in the
        middle of opening another image, or a session, nor while a window here asks the
        user something: what is saved there is the image that was on screen as it opened.
        The tool of the socket ``asker`` is told if it waits for that, and that it does no
        more."""
        free, tell = is_free(), []
        if free:
            tell, self._told_to_wait = self._told_to_wait, tell
        elif is_asking() and not is_busy() and asker not in self._told_to_wait:
            self._told_to_wait.append(asker)
            tell = [asker]
        there = self._sockets()
        for socket in tell:
            if socket in there:
                self._write(socket, {"waits": not free})
        return free

    def _open_light_curves(self, asker):
        """A tool asks for Light curves and spectra, of the images here."""
        if not self._is_free(asker):
            QTimer.singleShot(AGAIN_MS, functools.partial(self._open_light_curves, asker))
            return
        self.main_window.show_time_series()

    def _open_image(self, path, asker=None):
        """Show an image a tool was given (it belongs here), in front."""
        if not self._is_free(asker):
            QTimer.singleShot(AGAIN_MS, functools.partial(self._open_image, path, asker))
            return
        window = self.main_window
        if os.path.exists(path):
            window.open_path(path)
        bring_forward(window, stays=True)

    def _status(self, text, timeout=8000):
        self.main_window.statusBar().showMessage(text, timeout)

    # ---------- Showing the image nearest a time ----------

    def show_time(self, iso, freq_mhz=None, passing=None):
        """Show the image nearest UTC ``iso`` (and of those, nearest
        ``freq_mhz``): of the cube in the current tab, if it is of about then,
        of the tab's folder, or, when the folders beside it are one per
        frequency (e.g. final_images/FREQ_36.81MHz/), of the one nearest
        ``freq_mhz``. ``passing``: the time is dragged along in the tool
        (True), or was let go there (False); without it the window comes to
        the front."""
        try:
            target = datetime.fromisoformat(iso)
        except ValueError:
            return
        self._waits = None
        if passing and self._looking == self._request:
            # (it would drop that before it: where finding one takes longer than the next is away, none would pass)
            self._waits = iso, freq_mhz, passing
            return
        tab = self.main_window.tab_widget.currentWidget()
        if self._until_listed is not None and self._until_listed[0] is not tab:
            self._until_listed = None  # (that was asked before this)
        plane = self._plane_about(tab, target, freq_mhz)
        if plane is not None:
            self._request += 1
            if not self._is_free(self._asker):
                again = functools.partial(self._show_time_again, self._request, iso, freq_mhz, passing)
                QTimer.singleShot(AGAIN_MS, again)
                return
            dragged = self._drag(tab, plane, bool(passing))
            if not dragged:
                tab.go_to_plane(plane)
            self._answer()
            if tab.plane == plane or dragged and passing:  # (else it was said why not)
                shown = tab.planes()[plane]
                self._say_shown(shown.label, abs((shown.time - target).total_seconds()), target)
            self._come_forward(passing)
            return
        if self._use_server_folder(tab, iso, freq_mhz, passing):
            return  # (asked again once the server's folder is listed)
        files = list(getattr(tab, "_file_list", None) or [])
        if not files:
            self._refuse("SolarViewer has no image open. Open one of that time there first")
            return
        # (the server's name, also in what is kept: another may have a folder
        # of the same path)
        remote = tab._server_image.server if getattr(tab, "_is_remote_mode", False) else ""
        if remote and tab._server_connection() is None:
            self._refuse(tab._why_away())
            return
        current = getattr(tab, "_file_list_index", -1)
        reference = files[current] if 0 <= current < len(files) else files[0]
        self._request += 1
        request = self._request
        self._looking = request if passing else None
        job = _Times(
            lambda progress: self._look_for(
                remote, files, reference, target, freq_mhz, passing, progress, lambda: request != self._request
            )
        )
        task = track_thread(job, "Finding the image…", self.main_window, stop=lambda: self._stop_looking(request))
        job.progress.connect(
            lambda done, total: task.update(label="Reading the images' times…", done=done, total=total)
        )
        job.done.connect(lambda result: self._found(request, tab, files, target, freq_mhz, passing, result))
        job.start()

    def _stop_looking(self, request):
        """The Stop of its pill was pressed: no image is shown for that time."""
        if request == self._request:
            self._request += 1  # (it is given up, as for a later time)
            self._looking = self._waits = None
            self._refuse("Stopped: the image of that time was not looked for")

    @staticmethod
    def _plane_about(tab, target, freq_mhz):
        """The plane that was being taken at the time ``target``, or the
        nearest to it, and of those nearest ``freq_mhz``, of the cube of times
        ``tab`` shows; None without one, or where it ends before that, or
        begins after it."""
        timeline = getattr(tab, "timeline", None)
        if timeline is None or not timeline.along_planes or not tab.planes().in_time:
            return None
        planes, plane = tab.planes(), None
        axis = next(axis for axis in planes.axes if axis.epoch is not None)
        if (target - axis.epoch).total_seconds() > axis.values.min():
            # The time of a plane is that at which its exposure begins, and the one asked for is nearest to
            # the middle of that. (It is as long as a step, where the header has that of all together.)
            step = float(np.median(np.abs(np.diff(axis.values))))
            lasts = min(exposure_time(getattr(tab, "current_header", None)) or 0.0, step)
            target -= timedelta(seconds=max(lasts - ROUNDED, 0.0) / 2)
        with suppress(ValueError):
            plane = planes.find(target.isoformat(), tab.plane)
            plane = planes.find(f"{freq_mhz} MHz", plane)  # (raises where there is one frequency)
        return plane

    def _show_time_again(self, request, *asked):
        """Something else came first (_is_free)."""
        if request == self._request and not sip.isdeleted(self):
            self.show_time(*asked)

    def _use_server_folder(self, tab, iso, freq_mhz, passing=None):
        """When the tab shows a cached copy of a server image but steps
        through the local cache (e.g. opened from its cached path), list the
        server's folder for it instead, and ask for ``iso`` again when that
        is done, or for what is asked for in the meantime. True if it did."""
        from ..remote.file_cache import server_name
        from .file_navigation import ServerImage

        if self._until_listed is not None:
            self._until_listed = tab, (iso, freq_mhz, passing)
            return True
        window = self.main_window
        connection = getattr(window, "remote_connection", None)
        cache = getattr(window, "remote_cache", None)
        if getattr(tab, "_is_remote_mode", False) or not getattr(tab, "imagename", "") or cache is None:
            return False
        image = tab.source_path()
        if connection is None or not connection.is_connected():
            return False
        source = cache.remote_source(image)
        if source is None or source[0] != server_name(connection):
            return False
        folder = posixpath.dirname(source[1])
        tab._note_server_image(ServerImage.of(connection, source[1], image))
        tab._file_list, tab._file_list_index = [], -1

        self._until_listed = tab, (iso, freq_mhz, passing)

        def listed():
            if sip.isdeleted(self) or self._until_listed is None or self._until_listed[0] is not tab:
                return
            asked, self._until_listed = self._until_listed[1], None
            if tab._file_list:
                self.show_time(*asked)
            else:
                self._refuse(f"{folder} on the server could not be read")

        tab._populate_remote_file_list(listed)
        return True

    # (These run in the background: listing and headers may be on a server.)

    def _look_for(self, remote, files, reference, target, freq_mhz, passing, progress, superseded):
        """(folder, its images, which of them is the one of the time ``target``,
        as it is Found, or None): of the tab's folder, or of the frequency
        folder beside it nearest ``freq_mhz``. It is given up once
        ``superseded()``: a later time was asked for."""
        path = posixpath if remote else os.path
        folder = path.dirname(reference)
        images = files
        if freq_mhz is not None and name_frequency(path.basename(folder)) is not None:
            siblings = self._frequency_folders(remote, path.dirname(folder))
            if siblings:
                nearest = min(siblings, key=lambda item: abs(item[0] - freq_mhz))[1]
                if nearest != folder:
                    folder = nearest
                    images = self._images_in(remote, folder)
                    reference = images[len(images) // 2] if images else None
        if not images:
            return folder, images, None
        key = (remote, tuple(images))
        headers = functools.partial(self._headers, remote)
        # (on a server, each is a way there and back: once a time dragged along is let go)
        look = None if remote and passing else headers
        # (by their names, if these do, else by their headers)
        known = self._times.get(key) or by_names(images, reference, headers)
        found = known and known.find(target, freq_mhz, look, superseded)
        if known is None or known.lacks_frequencies:
            known = by_headers(images, headers, progress, superseded)
            found = known and known.find(target, freq_mhz, look, superseded)
        if known and known is not self._times.get(key):
            # (a folder that is being written to is another with every image)
            self._times = {**dict(list(self._times.items())[-7:]), key: known}
        return folder, images, found

    def _frequency_folders(self, remote, parent):
        """[(MHz, folder)] of the folders in ``parent`` named for a frequency."""
        return self._listed(frequency_folders, remote, parent)

    def _images_in(self, remote, folder):
        """The images (FITS files, CASA images) in ``folder``, sorted."""
        return self._listed(images_in, remote, folder)

    def _listed(self, find, remote, folder):
        """What ``find`` (one of the two above) has of ``folder``: as it was
        found before, unless something was written there since (on the server:
        unless that is a while ago)."""
        stamp = int(time.monotonic() / SERVER_LISTING_S) if remote else os.stat(folder).st_mtime_ns
        kept, found = self._listings.get((find, remote, folder), (None, None))
        if kept != stamp:
            found = find(folder, self._server_files().listdir if remote else list_folder)
            self._listings[find, remote, folder] = stamp, found
        return found

    def _headers(self, remote, files, progress=None, cancelled=None):
        """{path: FITS header or None} of local or server ``files``; those
        not read yet stay None once ``cancelled()``."""
        if remote:
            return self._server_files().headers(files, progress=progress, cancelled=cancelled)
        headers = {}
        for n, path in enumerate(files, 1):
            if cancelled and cancelled():
                break
            headers[path] = _header_of(path)
            if progress and n % 50 == 0:
                progress(n, len(files))
        return headers

    def _server_files(self):
        """RemoteFiles of the main window's server (its headers are cached)."""
        from ..remote.remote_files import RemoteFiles

        connection = self.main_window.remote_connection
        if self._remote_files is None or self._remote_files.connection is not connection:
            self._remote_files = RemoteFiles(connection, self.main_window.remote_cache)
        return self._remote_files

    # ---------- Back here ----------

    def _found(self, request, *found):
        """The image of a time is found: it is shown, and that of the time it
        was dragged to meanwhile is looked for."""
        if sip.isdeleted(self):
            return
        if request == self._looking:
            self._looking = None
        self._show_nearest(request, *found)
        if self._waits is not None and self._looking is None:
            self.show_time(*self._waits)

    def _show_nearest(self, request, tab, files, target, freq_mhz, passing, result):
        """Show the image of the time ``target``, as it was found (``result``,
        of :meth:`_look_for`), a cube at its channel nearest ``freq_mhz``."""
        if request != self._request or sip.isdeleted(self):
            return  # a later click came in, or the window is closed
        if self._showing or not self._is_free(self._asker):
            # (in the middle of opening another, that would then come last)
            again = (request, tab, files, target, freq_mhz, passing, result)
            QTimer.singleShot(AGAIN_MS, functools.partial(self._show_nearest, *again))
            return
        if isinstance(result, Exception):
            self._refuse(f"The image could not be looked for: {why_failed(result)}")
            return
        if sip.isdeleted(tab) or tab.closed or getattr(tab, "_file_list", None) != files:
            return  # the tab moved on meanwhile, or was closed (a session opened in its place)
        folder, images, found = result
        if found is None:
            self._refuse(f"The images in {folder} have no observation times")
            return
        if found.span is not None:
            self._answer(self._why_none(tab, found.span, target))
            # (a time dragged past the last image of its day stays at that one)
            if passing is None or found.when.date() != target.date():
                if passing is False and self._dragged is not None:
                    self._let_go()  # (at the image that passed last)
                return
        else:
            self._answer()
        index, gap, freq = found[:3]
        freq = f", {freq:.2f} MHz" if freq is not None else ""
        self._showing = True
        dragged = shown = False
        try:
            if images is not files:
                tab.open_in_folder(folder, images, index)
            else:
                dragged = self._drag(tab, images[index], passing)
                if not dragged and index != tab._file_list_index:
                    tab._load_file_index(index, stepping=passing is not None)
            place = tab._file_list_index  # (its folder may have been listed anew)
            shown = 0 <= place < len(tab._file_list) and tab._file_list[place] == images[index]
            if passing is None and shown and tab.plane_count > 1:
                with suppress(ValueError):  # (it has no channels, or none near that)
                    channel = tab.planes().find(f"{freq_mhz} MHz", tab.plane)
                    if channel != tab.plane:
                        tab.go_to_plane(channel)
                    freq = f", {tab.planes()[channel].label}"
        finally:
            self._showing = False
        if shown or dragged and passing:  # (else it was said why not)
            self._say_shown(os.path.basename(images[index]), gap, target, freq)
        self._come_forward(passing)

    def _say_shown(self, name, gap, target, freq=""):
        """The image ``name`` is on screen, ``gap`` seconds from the time
        asked for."""
        away = f"{gap:.0f} s" if gap <= FAR else offset_text(gap)[1:]
        self._status(f"{name}: {away} from {target:%H:%M:%S}{freq}")

    def _refuse(self, why):
        """No image can be shown for a time, and ``why``: said here, and in the
        tool that asked, where the user looks."""
        self._status(why)
        self._answer(why)

    def _answer(self, why=""):
        """To the tool that asked: ``why`` no image is shown, or, after that,
        that one is again."""
        if (why or self._refused) and self._asker in self._sockets():
            self._write(self._asker, {"no_image": why})
        self._refused = why

    @staticmethod
    def _why_none(tab, span, target):
        """That the images of ``tab``'s folder (the first and the last time in
        ``span``), and of the cube in it, are of other times."""
        times = [*span, *filter(None, tab.planes().series_of(tab.plane)[1])]
        first, last = min(times), max(times)
        those = "image open in SolarViewer is" if first == last else "images open in SolarViewer are"
        if first.date() != last.date():
            when = f"{first:%Y-%m-%d %H:%M} to {last:%Y-%m-%d %H:%M}"
        else:
            to = f" to {last:%H:%M}" if (first.hour, first.minute) != (last.hour, last.minute) else ""
            when = f"{first:%Y-%m-%d, %H:%M}{to}"
        gap = f", but none is of about {target:%H:%M}" if first < target < last else ""
        return f"The {those} of {when} UTC{gap}"

    def _come_forward(self, passing):
        """The window is in front, unless a time is dragged along in the tool."""
        if passing is None:
            bring_forward(self.main_window, stays=True)

    def _drag(self, tab, step, passing):
        """The time dragged along in a tool (``passing``), or let go there, is
        that of the image ``step`` of ``tab``: pictures of the images pass, as
        while the timeline's mark is dragged, and the one it is let go at is
        opened. Whether that could be (it is none of those on the timeline)."""
        self._rests.stop()
        self._dragged = None
        player = tab.page.player
        if passing is None or player.why_not(tab) or tab.timeline.place(step) < 0:
            return False
        if passing:
            player.scrub(tab, step)
            self._dragged = tab, step
            self._rests.start()
        else:
            player.let_go(tab, step)
            player.settle()  # (its picture may have been there: then it passes, and is the pane's image a moment later)
        return True

    def _let_go(self):
        """The time dragged along rests, or was let go where there is no image,
        or the tool is gone that would say where."""
        self._rests.stop()
        tab, step = self._dragged
        if sip.isdeleted(tab) or not tab.page.player.scrubbing:
            return  # (the user has gone on here)
        if not is_free() or tab.page.player.going_over or self._looking == self._request:
            self._rests.start()
        else:
            tab.page.player.let_go(tab, step)
