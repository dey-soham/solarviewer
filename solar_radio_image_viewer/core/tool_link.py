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
let go. {"open_image": path} opens an image here, and {"open_spectrum": path}
a dynamic spectrum in the dynamic spectrum viewer. To a tool that said hello:
{"open": path, "raise": true} (the dynamic spectrum viewer), {"raise": true},
{"theme": "light"}, {"close": true} (all of them), and to the dynamic spectrum
viewer {"images": [{"time": "<UTC ISO time>", "freq_mhz": f, "bandwidth_mhz":
b, "exposure_s": s, "letter": "A"}, ...]}: the images on screen here, the
active pane's first (on_screen.py), whenever they change, at most ten times a
second. What an end does not know of a message it leaves alone.
"""

import functools
import itertools
import json
import math
import os
import posixpath
import time
from contextlib import suppress
from datetime import datetime, timedelta
from typing import NamedTuple

from PyQt5 import sip
from PyQt5.QtCore import QObject, QThread, QTimer, pyqtSignal
from PyQt5.QtNetwork import QLocalServer, QLocalSocket

from ..processing.companions import NAMED, frequency_folders, images_in, list_folder, name_frequency, usual_step
from ..processing.image_meta import exposure_time, image_header, observation_time, plane_frequency
from ..processing.series_frames import shared_frequencies
from ..ui.activity import track_thread
from ..ui.busy import is_busy
from .external_tools import SPECTRUM_VIEWER
from .on_screen import images_on_screen

ENV = "SOLARVIEWER_LINK"
_link_numbers = itertools.count(1)

TELL_S = 0.1  # the spectrum viewer is told of the images on screen that often at most

# Images this close in time (s) count as taken together (e.g. one per frequency)
SAME_TIME = 1.0
ROUNDED = 0.1  # s, as a header's time can be (WSClean writes tenths)
MOST_LOOKS = 20  # how often the headers of the images about a time are asked, for the one of it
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


def _nearest(target, times, freqs, exposure, freq_mhz):
    """(seconds from its time to ``target``, index) of the image that was being
    taken then, or of the nearest to it: they begin at the ``times`` (None: not
    known) and last ``exposure`` seconds. Of the frequencies ``freqs`` (MHz, one
    number for one channel) with an image about then it is of the one nearest
    ``freq_mhz``, if that is given. None if no time is known."""
    series = {}  # frequency -> [(time, index)]
    for index, (when, freq) in enumerate(zip(times, freqs)):
        if when is not None:
            series.setdefault(freq if freq_mhz and freq else None, []).append((when, index))
    if not series:
        return None

    def away(image):
        since = (target - image[0]).total_seconds()
        off = max(-since, since - exposure)
        return off if off > ROUNDED else 0.0, abs(since)

    best = {freq: min(images, key=away) for freq, images in series.items()}
    least = min(map(away, best.values()))[0]

    def about_then(freq):
        # (frequencies that take turns: within half a step, each has one of any time)
        step = usual_step(when for when, _ in series[freq]) or 0.0
        return away(best[freq])[0] <= max(least + SAME_TIME, step / 2)

    def order(freq):
        return (math.inf if freq is None else abs(freq - freq_mhz)) if freq_mhz else 0.0, away(best[freq])

    image = best[min(filter(about_then, best), key=order)]
    return away(image)[1], image[1]


def _header_of(path):
    """The FITS header of the image ``path`` on this computer, read without
    unpacking or exporting it; None if it cannot be read."""
    from astropy.io import fits

    from ..processing.fits_io import is_casa_image
    from ..remote.remote_files import casa_header

    try:
        return fits.Header.fromstring(casa_header(path)) if is_casa_image(path) else image_header(path)
    except Exception:
        return None


def _header_frequency(header):
    """Frequency (MHz) of an image from its header, or None: as in its title,
    that of the channel it shows."""
    frequency = plane_frequency(header)
    return None if frequency is None else frequency / 1e6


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
        self._times = {}  # (remote, folder files) -> (times, frequencies), of the last few
        self._listings = {}  # (what lists it, remote, folder) -> (stamp, listing)
        self._request = 0  # the latest request (earlier ones are dropped)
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
                QTimer.singleShot(
                    0, lambda m=message: self.show_time(m["show_time"], m.get("freq_mhz"), m.get("passing"))
                )
            if "open_image" in message:
                QTimer.singleShot(
                    0, lambda m=message: self._open_image(str(m["open_image"]))
                )
            if "open_spectrum" in message:
                QTimer.singleShot(
                    0, lambda m=message: self.main_window.open_spectrum(str(m["open_spectrum"]))
                )

    def _open_image(self, path):
        """Show an image a tool was given (it belongs here), in front."""
        if is_busy():  # in the middle of opening another, or a session
            QTimer.singleShot(50, functools.partial(self._open_image, path))
            return
        window = self.main_window
        if os.path.exists(path):
            window.open_path(path)
        if window.isMinimized():
            window.showNormal()
        window.raise_()
        window.activateWindow()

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
        tab = self.main_window.tab_widget.currentWidget()
        plane = self._plane_about(tab, target, freq_mhz)
        if plane is not None:
            self._request += 1
            if is_busy():
                again = functools.partial(self._show_time_again, self._request, iso, freq_mhz, passing)
                QTimer.singleShot(50, again)
                return
            dragged = self._drag(tab, plane, bool(passing))
            if not dragged:
                tab.go_to_plane(plane)
            if tab.plane == plane or dragged and passing:  # (else it was said why not)
                shown = tab.planes()[plane]
                self._say_shown(shown.label, abs((shown.time - target).total_seconds()), target)
            self._come_forward(passing)
            return
        if self._use_server_folder(tab, iso, freq_mhz, passing):
            return  # (asked again once the server's folder is listed)
        files = list(getattr(tab, "_file_list", None) or [])
        if not files:
            self._status(
                "To see the image at a spectrum's time, open an image from its folder first"
            )
            return
        # (the server's name, also in what is kept: another may have a folder
        # of the same path)
        remote = tab._server_image.server if getattr(tab, "_is_remote_mode", False) else ""
        if remote and tab._server_connection() is None:
            self._status(tab._why_away())
            return
        current = getattr(tab, "_file_list_index", -1)
        reference = files[current] if 0 <= current < len(files) else files[0]
        self._request += 1
        request = self._request
        job = _Times(
            lambda progress: self._candidates(
                remote, files, reference, target, freq_mhz, passing, progress, lambda: request != self._request
            )
        )
        task = track_thread(job, "Finding the image…", self.main_window)
        job.progress.connect(
            lambda done, total: task.update(label="Reading the images' times…", done=done, total=total)
        )
        job.done.connect(
            lambda result: self._show_nearest(request, tab, files, target, freq_mhz, passing, result)
        )
        job.start()

    @staticmethod
    def _plane_about(tab, target, freq_mhz):
        """The plane nearest the time ``target``, and of those nearest
        ``freq_mhz``, of the cube of times ``tab`` shows; None without one, or
        where it ends before that, or begins after it."""
        timeline = getattr(tab, "timeline", None)
        if timeline is None or not timeline.along_planes:
            return None
        planes, plane = tab.planes(), None
        with suppress(ValueError):
            plane = planes.find(target.isoformat(), tab.plane)
            plane = planes.find(f"{freq_mhz} MHz", plane)  # (raises where there is one frequency)
        return plane

    def _show_time_again(self, request, *asked):
        """Another image was being opened, which would have come last."""
        if request == self._request and not sip.isdeleted(self):
            self.show_time(*asked)

    def _use_server_folder(self, tab, iso, freq_mhz, passing=None):
        """When the tab shows a cached copy of a server image but steps
        through the local cache (e.g. opened from its cached path), list the
        server's folder for it instead, and ask for ``iso`` again when that
        is done. True if it did."""
        from ..remote.file_cache import server_name
        from .file_navigation import ServerImage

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

        def listed():
            if tab._file_list:
                self.show_time(iso, freq_mhz, passing)
            else:
                self._status(f"Could not list {folder} on the server")

        tab._populate_remote_file_list(listed)
        return True

    # (These run in the background: listing and headers may be on a server.)

    def _candidates(self, remote, files, reference, target, freq_mhz, passing, progress, superseded):
        """(folder, images, times, frequencies, exposure) to choose the one of
        the time ``target`` from: the tab's folder, or the frequency folder
        beside it nearest ``freq_mhz``. Reading stops early once
        ``superseded()``: a later click came in."""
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
            return folder, [], [], [], 0.0
        key = (remote, tuple(images))
        known = self._times.get(key)
        if known is None:
            known = self._read_times(remote, images, reference, progress, superseded)
            if superseded():
                return folder, [], [], [], 0.0  # (some times unread: not to keep)
            # (a folder that is being written to is another with every image)
            self._times = {**dict(list(self._times.items())[-7:]), key: known}
        times, freqs, exposure, named = known
        if named and not (remote and passing):  # (dragged along on a server: once it is let go)
            times = self._times_of_headers(remote, images, times, freqs, exposure, target, freq_mhz, superseded)
        return folder, images, times, freqs, exposure

    def _times_of_headers(self, remote, images, times, freqs, exposure, target, freq_mhz, superseded):
        """``times``, which are by the names of the ``images``, with those of the
        headers in their place for the image of the time ``target`` and the one
        before and after it. (A name may leave out the fraction of the second, or
        have the middle of an exposure that is not always as long: by the names
        the last second of one image was the next one's.)"""
        times, asked = list(times), set()
        for _ in range(MOST_LOOKS):  # (several can be of one second)
            found = _nearest(target, times, freqs, exposure, freq_mhz)
            if found is None or superseded():
                break
            at = found[1]
            of_it = [i for i, when in enumerate(times) if when is not None and freqs[i] == freqs[at]]
            of_it.sort(key=times.__getitem__)
            place = of_it.index(at)
            near = [i for i in of_it[max(place - 1, 0) : place + 2] if i not in asked]
            if not near:
                break
            asked.update(near)
            headers = self._headers(remote, [images[i] for i in near])
            for i in near:
                when = observation_time(headers.get(images[i]))
                if when is not None and abs((when - times[i]).total_seconds()) <= NAMED:
                    times[i] = when
        return times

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

    def _read_times(self, remote, files, reference, progress, superseded):
        """(times, frequencies, exposure in s, whether the times are by the
        names) of ``files``: from their names when every name has a time that
        agrees with ``reference``'s header (reading thousands of headers over SSH
        takes minutes), else their headers: also where there are several
        frequencies, and neither the names nor their folder's say which."""
        path = posixpath if remote else os.path
        names = [observation_time(None, p) for p in files]
        freqs = [name_frequency(p) for p in files]

        def shared(times, freqs):
            """One number for one channel. Images without a frequency of their
            own have their folder's."""
            folders = (path.basename(path.dirname(p)) for p in files)
            freqs = [name_frequency(folder) if f is None else f for f, folder in zip(freqs, folders)]
            return [f and f / 1e6 for f in shared_frequencies(times, [f and f * 1e6 for f in freqs])]

        if all(names):
            asked = [reference]
            if None in shared(names, freqs):  # (the ones before and after it, too: are they of its frequency?)
                order = sorted(range(len(files)), key=names.__getitem__)
                place = order.index(files.index(reference))
                asked = [files[i] for i in order[max(place - 1, 0) : place + 2]]
            headers = self._headers(remote, asked)
            header = headers.get(reference)
            real = observation_time(header, None) if header is not None else None
            late = 0.0 if real is None else (names[files.index(reference)] - real).total_seconds()
            own = {_header_frequency(headers.get(p)) for p in asked if len(asked) > 1}
            if abs(late) <= NAMED and len(set(shared_frequencies([None] * len(own), [f and f * 1e6 for f in own]))) < 2:
                # (where the names say a later time than the headers, it is the middle of the exposure)
                exposure = exposure_time(header) or max(2 * late, 0.0)
                times = [when - timedelta(seconds=late) for when in names]
                return times, shared(times, freqs), exposure, True
        headers = self._headers(remote, files, progress, superseded)
        times = [observation_time(headers.get(p), p) for p in files]
        freqs = [f if f is not None else _header_frequency(headers.get(p)) for p, f in zip(files, freqs)]
        return times, shared(times, freqs), exposure_time(headers.get(reference)) or 0.0, False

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

    def _show_nearest(self, request, tab, files, target, freq_mhz, passing, result):
        """Show the image nearest ``target`` of those found (``result``), a
        cube at its channel nearest ``freq_mhz``."""
        if request != self._request or sip.isdeleted(self):
            return  # a later click came in, or the window is closed
        if self._showing or is_busy():
            # In the middle of opening another, which would then come last
            again = (request, tab, files, target, freq_mhz, passing, result)
            QTimer.singleShot(50, functools.partial(self._show_nearest, *again))
            return
        if isinstance(result, Exception):
            self._status(f"Could not find the image: {result}")
            return
        if sip.isdeleted(tab) or tab.closed or getattr(tab, "_file_list", None) != files:
            return  # the tab moved on meanwhile, or was closed (a session opened in its place)
        folder, images, times, freqs, exposure = result
        found = _nearest(target, times, freqs, exposure, freq_mhz)
        if found is None:
            self._status(f"The images in {folder} have no observation times")
            return
        gap, index = found
        freq = f", {freqs[index]:.2f} MHz" if freqs[index] is not None else ""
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
        self._status(f"{name}: {gap:.0f} s from {target:%H:%M:%S}{freq}")

    def _come_forward(self, passing):
        """The window is in front, unless a time is dragged along in the tool."""
        if passing is None:
            window = self.main_window
            window.raise_()
            window.activateWindow()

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
        """The time dragged along rests, or the tool is gone that would say
        where it was let go."""
        tab, step = self._dragged
        if sip.isdeleted(tab) or not tab.page.player.scrubbing:
            return  # (the user has gone on here)
        if is_busy() or tab.page.player.going_over:
            self._rests.start()
        else:
            tab.page.player.let_go(tab, step)
