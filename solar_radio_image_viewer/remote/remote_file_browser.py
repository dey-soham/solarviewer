"""
The window of Open… (ui/open_window.py) for the images of a server: the same columns,
keys and words, over the files that are there (server_files.ServerDisk). A switch at its
top goes over to the files of this computer, and back.

What is opened is copied to this computer first, into the RemoteFileCache; the foot of
the window says how much of it has come. The column at the left says what the copies
take. A connection that is lost is said where the files are, with the button that makes
it again.

To ``pick`` a folder or a file of the server, for another window, copies nothing.
"""

import posixpath
import threading
import time
from functools import partial

from PyQt5.QtCore import QSize, Qt, QThread, QTimer, pyqtSignal
from PyQt5.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from ..processing.fits_io import named_as_casa_image, named_as_fits
from ..ui.errors import ask
from ..ui.messages import Banner, job_bar
from ..ui.open_image import EVERYTHING, IMAGES
from ..ui.open_window import (
    CASA, FOLDER, IMAGE, OPENS, OTHER, REST_MS, Disk, OpenWindow, Place,
)
from ..ui.styles import SPACE_M, SPACE_S, SPACE_XS
from ..ui.widgets import WrappedLabel, kicker, link_button, rule, segmented
from ..utils.reasons import because, why_failed
from ..utils.sizes import size_text
from ..utils.words import counted
from .browser_parts import waited
from .download_thread import DownloadThread
from .file_cache import RemoteFileCache
from .server_files import Question, ServerDisk, base_finished
from .transfer import FetchLine

LOOKED_AFTER_MS = 1000  # so often it is looked whether the server is still there
SERVER_REST_MS = 200  # a file chosen for so long is asked for: each takes a few trips to the server


class ReconnectThread(QThread):
    """Connects again with the parameters the connection was made with."""

    done = pyqtSignal(bool)

    def __init__(self, connection):
        super().__init__()
        self.connection = connection
        self._aborted = False

    def run(self):
        try:
            ok = self.connection.reconnect()
        except Exception as e:
            self.connection.last_error = str(e)
            ok = False
        if self._aborted:
            self.connection.last_error = "Connecting to it was stopped"
        self.done.emit(bool(ok))

    def abort(self):
        """Give up: the connection is closed as soon as there is one, which
        ends a wait for the server. (Reaching the server cannot be
        interrupted; it takes at most the timeout.)"""
        self._aborted = True
        threading.Thread(target=self._close, name="ssh-reconnect-cancel", daemon=True).start()

    def _close(self):
        while not self.isFinished():
            self.connection.abort()
            time.sleep(0.05)


class _Away(QWidget):
    """In the place of the files, while the server cannot be asked for them: what is
    the matter, and the button that mends it."""

    def __init__(self, parent):
        super().__init__(parent)
        column = QVBoxLayout(self)
        column.setSpacing(SPACE_S)
        self.what, self.why = QLabel(), QLabel()
        for label, role in ((self.what, "Strong"), (self.why, "Label")):
            label.setObjectName(role)
            label.setAlignment(Qt.AlignCenter)
            label.setWordWrap(True)
            label.setTextFormat(Qt.PlainText)
            column.addWidget(label)
        column.addSpacing(SPACE_S)
        self.button = QPushButton()
        self.button.setObjectName("PrimaryButton")  # (the window's own can do nothing meanwhile)
        self.button.setAutoDefault(False)
        column.addWidget(self.button, 0, Qt.AlignHCenter)


class _Copies(QFrame):
    """Under the folders of a server, always in sight: the way to another server, and the
    room that copies take on this computer."""

    def __init__(self):
        super().__init__()
        self.setToolTip(
            "What you open from a server is copied to this computer first, and opens at once "
            "the next time. The copies stay until you clear them.")
        around = QVBoxLayout(self)
        around.setContentsMargins(0, 0, SPACE_S, 0)
        around.setSpacing(SPACE_XS)
        line = QVBoxLayout()
        line.setContentsMargins(SPACE_S, 0, 0, 0)
        line.addWidget(rule())
        around.addLayout(line)
        self.other_row = Place("server", "Another server…", "")
        self.other_row.setToolTip("Connect to another server, and open from that")
        around.addWidget(self.other_row)
        column = QVBoxLayout()
        column.setContentsMargins(SPACE_S, SPACE_XS, 0, 0)
        column.setSpacing(SPACE_XS)
        around.addLayout(column)
        heading = kicker("Kept on this computer")
        heading.setWordWrap(True)  # (the column can be made narrower)
        column.addWidget(heading)
        row = QHBoxLayout()
        row.setSpacing(SPACE_S)
        self.text = WrappedLabel(role="Label")
        self.clear_link = link_button("Clear…", flush=True)
        row.addWidget(self.text, 1)
        row.addWidget(self.clear_link, 0, Qt.AlignTop)
        column.addLayout(row)

    def say(self, size, count):
        self.text.setText(f"{counted(count, 'file')}, {size_text(size)}" if count else "Nothing yet")
        self.clear_link.setVisible(bool(count))


class RemoteFileBrowser(OpenWindow):
    """See the module. It shows the files of the server of ``connection``, or those of this
    computer to ``begin`` with if that is "computer", in the folder ``start``.

    ``folders``: a folder of images may be opened as one thing, and whatever else the main
    window opens. ``pick``: a "folder" or a "file" is chosen on the server, and nothing copied."""

    fileSelected = pyqtSignal(str, bool)  # the image to open: its path here, and whether it is a server's
    pathPicked = pyqtSignal(str)  # the path on the server, with ``pick``
    serverChanged = pyqtSignal(object)  # the SSHConnection to another server, made here

    _last_paths = {}  # a server (file_cache.server_name) -> the folder shown there last
    _running = set()  # the threads that are not over, kept from the garbage collector

    LEAST = QSize(760, 440)
    HOST_ROOM = 160  # pixels, for the server's name on the switch

    def __init__(
        self, connection, cache=None, parent=None, pick=None, can_switch_server=False, begin="server", start="",
        folders=False,
    ):
        self.connection = connection
        self.cache = cache or RemoteFileCache()
        self.pick = pick
        self.can_switch_server = can_switch_server
        self.server, self.computer = ServerDisk(connection, self.cache), Disk()
        self._left_at = {}  # a disk -> (its folder, those gone back to), while the other is shown
        self._no_list = False  # the folder could not be listed, for want of a connection
        self._said_away = None  # what was said of the connection that is lost
        self._since = 0.0  # when the folder was asked for
        self._download = self._reconnect = None  # the threads at it
        self._size = 0, 0  # of the copies: (bytes, files)
        disk = self.computer if begin == "computer" and pick is None else self.server
        super().__init__(parent, "", start, EVERYTHING if folders else IMAGES, folders, disk)
        self.setMinimumSize(self.LEAST)
        self.setAcceptDrops(pick is None)  # (what is dropped is this computer's)
        self._watch = QTimer(self, interval=LOOKED_AFTER_MS, timeout=self._look_around)
        self._watch.start()

    # ------------------------------------------------------------ what it is made of
    def _build(self, several):
        self._several = several
        super()._build(several)
        self.banner = Banner()
        self.banner.setProperty("under", "line")
        self.banner.setProperty("over", "edges")
        around = QVBoxLayout()
        around.setContentsMargins(SPACE_M, 0, SPACE_M, 0)
        around.addWidget(self.banner)
        self.list_column.insertLayout(0, around)
        self.away = _Away(self.view)
        self.away.button.clicked.connect(lambda: self._connect_again())
        self.away.hide()
        self.in_list.append(self.away)
        self.copies = _Copies()
        self.copies.other_row.setVisible(self.can_switch_server)
        self.copies.other_row.clicked.connect(lambda: self._to_another_server())
        self.copies.clear_link.clicked.connect(lambda: self._clear_copies())
        self.places.layout().addWidget(self.copies)
        self.job = FetchLine(bar=job_bar(self.foot))  # (along the upper edge of the foot, as in any window)
        self.job.stop_button.setProperty("foot", "true")
        self.job.hide()
        self.foot.layout().insertWidget(1, self.job, 1)
        self._as_the_disk_is()
        self._measure_copies()

    def _build_head(self):
        head = super()._build_head()
        self.switch = segmented(("This computer", ""))
        self.computer_button, self.server_button = (self.switch.layout().itemAt(n).widget() for n in range(2))
        self.server_button.setChecked(self.on_server)
        self.switch.chosen.connect(self._go_over)
        row = head.layout()
        row.insertWidget(0, self.switch)
        self.switch.setVisible(self.pick is None)  # (in its place: before, it is a window of its own for a moment)
        if self.pick is None:
            row.insertSpacing(1, SPACE_S)
        return head

    def _in_order(self):
        order = super()._in_order()
        at = order.index(self.view)
        under = self.copies.other_row, self.copies.clear_link
        return [self.computer_button, self.server_button, *order[:at], *under, *order[at:]]

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.job.bar.setGeometry(0, 0, self.width(), self.job.bar.sizeHint().height())

    # -------------------------------------------------- the server, or this computer
    @property
    def on_server(self):
        """Whether it is the server's files that are shown."""
        return self.disk is self.server

    @property
    def current_path(self):
        """The folder of the server that is shown, or was last."""
        folder = self.folder if self.on_server else self._left_at.get(self.server, ("", []))[0]
        return folder or self._last_paths.get(self.server.host, "/")

    def _as_the_disk_is(self):
        """What the window has of the server is there while its files are shown."""
        host = self.server.host
        self.server_button.ensurePolished()
        self.server_button.setText(self.server_button.fontMetrics().elidedText(host, Qt.ElideMiddle, self.HOST_ROOM))
        self.server_button.setToolTip(f"The files on {self.connection.connection_info}")
        what = {"folder": "Choose a folder on", "file": "Choose an image on"}.get(self.pick, "Open from")
        self.setWindowTitle(f"{what} {host}" if self.on_server else "Open")
        self.copies.setVisible(self.on_server and self.pick is None)
        self.places.menu_of = self._offer_forget if self.on_server else None
        one = self.on_server or not self._several
        self.view.setSelectionMode(self.view.SingleSelection if one else self.view.ExtendedSelection)
        self._resting.setInterval(SERVER_REST_MS if self.on_server else REST_MS)
        self.banner.hide()

    def _go_over(self, number):
        """To the files of this computer (0), or to the server's."""
        disk = self.server if number else self.computer
        if disk is self.disk:
            return
        self._left_at[self.disk] = self.folder, self._back
        self._show_disk(disk, *self._left_at.pop(disk, ("", [])))

    def step_tab(self, _step):
        """Ctrl+Tab and Ctrl+Shift+Tab (ui.app_keys): the files of the other computer."""
        if self.pick is None and self.head.isEnabled():
            self.switch.choose(1 - self.switch.index())

    def _show_disk(self, disk, folder="", back=()):
        self.disk, self.folder, self._back = disk, folder, list(back)
        self._no_list, self._said_away = False, None
        self._inside.clear()
        self._as_the_disk_is()
        self.begin_at(folder)

    def begin_at(self, start):
        if self.on_server:
            start = start or self._last_paths.get(self.server.host) or self.disk.home()
        super().begin_at(start)

    def _be_in(self, folder):
        super()._be_in(folder)
        if self.on_server and not folder.startswith("~"):
            self._last_paths[self.server.host] = folder

    def dropEvent(self, event):
        self.switch.choose(0)
        super().dropEvent(event)

    def _offer_forget(self, menu, path):
        """(A right click on a recent folder of the server.)"""
        menu.addAction("Remove from Recent", partial(self._forget_recent, path))
        menu.addAction("Clear Recent", lambda: self._forget_recent())

    def _forget_recent(self, folder=""):
        self.server.forget_recent(folder)
        self._show_places()

    # -------------------------------------------------------------- what is chosen
    def what_it_does(self, files, folder, holds):
        if not self.on_server:
            return super().what_it_does(files, folder, holds)
        if self.pick == "folder":
            able = not self._listing and not self._in_the_dark and all(file.kind == FOLDER for file in files)
            path = files[0].path if files else self.folder
            return "Use this folder", able, f"Uses {path}" if able else ""
        verb, able, says = super().what_it_does(files, folder, holds)
        chosen, connected = files[0] if files else None, self.connection.is_connected()
        if self._in_the_dark:
            return verb, False, ""
        if chosen is not None and chosen.kind == OTHER:
            says = "SolarViewer opens FITS files, CASA images and dynamic spectra"
        elif chosen is not None and chosen.kind in OPENS:
            if self.pick == "file":
                return "Choose", able, ""
            if not (chosen.here or connected):
                return verb, False, f"It cannot be fetched: {self.server.host} is not connected"
            if not connected and chosen.kind in (CASA, IMAGE):
                says = ""  # (the others would have to be fetched)
            says = ". ".join(filter(None, (self._to_fetch(chosen), says)))
        elif able and holds is not None and holds.images:
            here, several = self._copy_of(holds.first), holds.images > 1
            if not (here or connected):
                them = "They" if several else "It"
                return verb, False, f"{them} cannot be fetched: {self.server.host} is not connected"
            others = "as you go to them" if connected else f"once {self.server.host} is connected again"
            says = f"The first is {'' if here else 'fetched and '}shown" + f", the others {others}" * several
        return verb, able, says

    @property
    def _in_the_dark(self):
        """Whether nothing is known of the folder, for want of a connection."""
        return self._no_list and not self.model.files

    def _copy_of(self, path):
        """The copy on this computer of the server's image ``path``, or ""."""
        row = self.model.row_of(path)
        return self.model.rows[row].here if row is not None else self.server.files.cached(path, ask=False) or ""

    @staticmethod
    def _to_fetch(file):
        if file.here:
            return "Its copy is on this computer"
        size = file.holds if file.kind == CASA else size_text(file.size)
        return f"{size} to fetch, and to keep here until you clear the copies" if size else ""

    def open_file(self, file):
        if file.kind == FOLDER or self.pick != "folder":
            super().open_file(file)

    def go(self):
        if self.pick != "folder":
            super().go()
        elif self.open_button.isEnabled():
            self._take([file.path for file in self.files_chosen()] or [self.folder])

    def _enter(self, asked, found):
        """The path typed is that of a file: one that does not open is only gone to."""
        path = asked[1]
        opens = self.pick != "folder" and (named_as_fits(path) or named_as_casa_image(path))
        if self.on_server and found and not isinstance(found, Exception) and found != FOLDER and not opens:
            self.go_to(posixpath.dirname(path), stand_on=path)
        else:
            super()._enter(asked, found)

    def _take(self, paths):
        path = paths[0]
        if not self.on_server:
            self.chosen = paths
            self._leave(path, False)
        elif self.pick:
            self.server.remember(path if self.pick == "folder" else posixpath.dirname(path))
            self.chosen = [path]
            self.accept()
            self.pathPicked.emit(path)
        else:
            holds = self._inside.get(path)
            first = holds.first if holds is not None and holds.images else path
            self._fetch(first, self._copy_of(first))

    def _leave(self, path, from_server):
        """Close, then say what was chosen: opening it can take a while, and is seen
        in the window behind this one."""
        self.accept()
        self.fileSelected.emit(path, from_server)

    # ------------------------------------------------------------------- fetching
    def _fetch(self, path, here=""):
        """Open the server's image ``path``: its copy, if it is ``here``, or once it is."""
        self._image = path
        if here:
            self._fetched(here)
            return
        if not self.connection.is_connected():
            self._look_at_connection()
            return
        # (it looks the file up first: the list may be old)
        thread = DownloadThread(self.connection, self.cache, path)
        thread.progress.connect(self.job.on_progress)
        thread.phase.connect(self.job.on_phase)
        thread.finished.connect(self._fetched)
        thread.error.connect(self._not_fetched)
        self._download = thread
        self.banner.hide()
        self._work_on(partial(self.job.fetch, posixpath.basename(path), self._stop_fetching))
        self._start(thread)

    def _fetched(self, copy):
        self._download = None
        self.server.remember(posixpath.dirname(self._image))
        self._leave(copy, True)

    def _not_fetched(self, reason):
        self._download = None
        self._rest()
        if self.connection.is_connected():
            name, why = posixpath.basename(self._image), reason.rstrip(".")
            if why.startswith(self._image + " "):  # (its name stands before it)
                why = "it" + why[len(self._image):]
            again = "Try again", partial(self._fetch, self._image)
            self.banner.say(f"{name} could not be fetched: {why}.", "error", again)
        else:
            self._look_at_connection()

    def _stop_fetching(self):
        """What came of it is deleted."""
        thread, self._download = self._download, None
        if thread is not None:
            _silence(thread)
            thread.cancel()
            self._rest()

    def _work_on(self, begin):
        """The foot says how far some work is, which ``begin`` has it say; the rest of the
        window is held still."""
        self._hold(True)
        self.will.hide()
        self.job.show()
        begin()
        self.job.stop_button.setFocus()

    def _rest(self):
        """The work is over."""
        self.job.end()
        self.job.hide()
        self.will.show()
        self._hold(False)
        self.view.setFocus(Qt.OtherFocusReason)
        self._settle()

    def _hold(self, held):
        for part in (self.head, self.columns, *self.shortcuts):
            part.setEnabled(not held)
        for button in (self.cancel_button, self.open_button):
            button.setVisible(not held)

    def _start(self, thread):
        """Start ``thread``, kept until it is over: closing the window does not wait for it."""
        self._running.add(thread)
        base_finished(thread).connect(partial(self._running.discard, thread))
        thread.start()

    # ------------------------------------------------------------- the connection
    def _list(self, *which, **chosen):
        self._since = time.monotonic()
        self.waiting.setText("Listing the files…")
        super()._list(*which, **chosen)

    def _look_around(self):
        """Each second: for how long the folder is waited for, and whether the server is there."""
        if self._listing and not self._slow.isActive():
            self.waiting.setText(waited("Listing the files…", self._since))
            self._say_it_goes_on()
        self._look_at_connection()

    def _could_not_list(self, error):
        """(What was listed before stays, for want of a connection: it is still there.)"""
        self._no_list = self.on_server and not self.connection.is_connected()
        if self._no_list:
            self._said_away = None  # (said once more, to somebody who has asked once more)
            self._look_at_connection()
        else:
            super()._could_not_list(error)

    def _look_at_connection(self):
        """The server may have gone, or have come back (the main window connects again, too)."""
        if not self.on_server or self._listing or self._reconnect is not None or self._download is not None:
            return
        if self.connection.is_connected():
            if self._no_list:
                self._no_list = False
                self.list_again()
            if self._said_away is not None:
                self._said_away = None
                self.banner.hide()
                self._inside.clear()  # (what could not be looked into meanwhile)
                self._settle()
                self._scrolled.start()  # (nor could headers be read)
            return
        host, refused = self.server.host, self.connection.login_refused is not None
        what = f"{host} did not accept the sign-in" if refused else f"The connection to {host} is lost"
        if refused and not self.can_switch_server:
            why, verb = "Close this window and connect again.", ""
        else:
            why, verb = self._why_away(), "Sign in again…" if refused else "Connect again"
        said = what, why, verb, self._in_the_dark
        if said == self._said_away:  # (once: the banner can be closed)
            return
        self._said_away = said
        self.banner.hide()
        if self._in_the_dark:
            self.away.what.setText(what)
            self.away.why.setText(why)
            self.away.button.setText(verb)
            self.away.button.setVisible(bool(verb))
            self._say_in_list(self.away)
        else:
            text = f"{what}." if refused and verb else f"{what}. {why}"  # (the window to sign in with says why)
            self.banner.say(text, "warning", (verb, self._connect_again) if verb else None)
        self._settle()

    def _why_away(self):
        error = self.connection.login_refused or self.connection.last_error
        if not error:
            return "The server stopped answering."
        from .connection_parts import in_short

        return in_short(error, self.connection.connect_params, self.connection.timeout).rstrip(".") + "."

    def _connect_again(self):
        """(A sign-in that the server refused is not repeated as it was: it is asked for.)"""
        if self.connection.login_refused is not None:
            self._to_another_server(sign_in_again=True)
            return
        self._reconnect = thread = ReconnectThread(self.connection)
        thread.done.connect(self._connected_again)
        self._work_on(lambda: self.job.start(f"Connecting to {self.server.host} again…", self._stop_connecting))
        self._start(thread)

    def _connected_again(self, ok):
        self._reconnect = None
        self._rest()
        self._said_away = None if not ok else self._said_away  # (it is said why not, though that was said before)
        self._look_at_connection()

    def _stop_connecting(self):
        thread, self._reconnect = self._reconnect, None
        if thread is not None:
            _silence(thread)
            thread.abort()
            self.connection.last_error = "Connecting to it was stopped"
            self._rest()
            self._said_away = None
            self._look_at_connection()

    def _to_another_server(self, sign_in_again=False):
        """Connect to another server, or to this one that refused the sign-in, and show
        the files there. The main window takes the connection too (serverChanged)."""
        from .connection_dialog import ConnectionDialog

        made = []
        dialog = ConnectionDialog(self)
        dialog.connectionEstablished.connect(made.append)
        if sign_in_again:
            dialog.sign_in_again(self.connection)
        dialog.exec_()
        if not made or made[0] is self.connection:
            return
        for purpose in list(self._asked):
            self._forget(purpose)
        self.server.close()
        self._left_at.pop(self.server, None)
        self.connection = made[0]
        self.server = ServerDisk(self.connection, self.cache)
        self.serverChanged.emit(self.connection)
        self._show_disk(self.server)
        self._measure_copies()

    # ----------------------------------------------------------------- the copies
    def _measure_copies(self):
        """(On a thread: each copy is looked at.)"""
        if self.pick is None:
            self.copies.text.setText("…")
            self.copies.clear_link.hide()
            self._ask("copies", None, self.cache.get_cache_size, self._measured)

    def _measured(self, _key, size):
        self._size = (0, 0) if isinstance(size, Exception) else size
        self.copies.say(*self._size)

    def _clear_copies(self):
        size, count = self._size
        keep = self.cache.in_use()  # (the images on screen are read again from their copies)
        those = f"The {'copy' if count == 1 else 'copies'} of {counted(count, 'file')}"
        text = (
            f"{those} from servers ({size_text(size)}) {'is' if count == 1 else 'are'} deleted from this computer. "
            "The files on the servers stay as they are, and are fetched again when they are next opened.")
        if keep:
            text += (
                " That of the image on screen stays." if len(keep) == 1
                else f" Those of the {len(keep)} images on screen stay.")
        if not ask(self, "Clear the copies?", text, "Clear"):
            return
        self._work_on(lambda: self.job.start("Clearing the copies…"))  # (nothing is opened meanwhile: they are going)
        self._ask("copies", None, partial(self.cache.clear_cache, keep), self._cleared)

    def _cleared(self, _key, answer):
        self._rest()
        for file in self.model.files:
            file.here = file.here and self.server.copy_of(file)
        self.view.viewport().update()
        if isinstance(answer, Exception):
            closed = isinstance(answer, PermissionError)
            why = "you have no permission to delete them" if closed else why_failed(answer)
            self.banner.say(because("Not all of the copies could be cleared", why), "error")
        self._measure_copies()

    # ------------------------------------------------------------------- threads
    def _ask(self, purpose, key, question, slot):
        """As the window's own, but what is asked of the server is ended when it is no
        longer wanted, not only forgotten."""
        asked = Question()
        super()._ask(purpose, key, partial(asked.answer, question), slot)
        if purpose in self._asked:
            self._asked[purpose].question = asked

    def _forget(self, purpose):
        before = self._asked.get(purpose)
        super()._forget(purpose)
        if before is not None and hasattr(before, "question"):
            before.question.stop()

    # -------------------------------------------------------------------- leaving
    def reject(self):
        """Esc and Cancel: what is under way is stopped first."""
        if self._download is not None:
            self._stop_fetching()
        elif self._reconnect is not None:
            self._stop_connecting()
        else:
            super().reject()

    def closeEvent(self, event):
        """(The main window has the same connection: one that is being made again goes on.)"""
        self._stop_fetching()
        if self._reconnect is not None:
            _silence(self._reconnect)
            self._reconnect = None
        super().closeEvent(event)

    def done(self, result):
        self._watch.stop()
        super().done(result)
        self.server.close()


def _silence(thread):
    """Disconnect ``thread``'s own signals (not QThread's finished)."""
    for name in ("finished", "error", "done", "progress", "phase"):
        if name in type(thread).__dict__:
            try:
                getattr(thread, name).disconnect()
            except (TypeError, RuntimeError):
                pass
