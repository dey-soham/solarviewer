"""
Connecting to a server.

At the left are the saved servers, as cards: a click connects. At the right is the
server in question: its address, the name there and the password, or a key; and in a
closed block its port, the way to it through another server and what it is called
here. Until a server is saved that form is all there is, and says over it what a
connection is like. The foot says where all that leads, and shows connecting and
testing, which run in a thread (they can take the whole timeout) and can be stopped.

Passwords and passphrases are kept in the system keyring only, and only when
the user has them remembered there: the file of saved servers never has them.
"""

import contextlib
import dataclasses
import getpass
import json
import logging
import os
import re
import shlex
import threading
import time
import traceback
import weakref
from pathlib import Path
from typing import List, Optional

from PyQt5.QtCore import QSize, Qt, QThread, QTimer, pyqtSignal
from PyQt5.QtWidgets import (
    QAbstractButton,
    QApplication,
    QCheckBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QVBoxLayout,
    QWidget,
)

from ..ui.activity import ActivityLabel
from ..ui.background import Cancelled, run_in_thread
from ..ui.errors import ask
from ..ui.icons import add_icon, set_icon
from ..ui.messages import toast
from ..ui.saving import not_written
from ..ui.styles import CONTROL_HEIGHT, SPACE_L, SPACE_M, SPACE_S, SPACE_XS, set_tone
from ..ui.widgets import ElidedLabel, PathEdit, ScrollPage, WrappedLabel, discard, hint, link_button, quiet_button
from ..ui.work_window import WorkWindow
from ..utils.reasons import capital, not_installed, why_failed
from ..utils.words import counted
from .browser_parts import waited
from .connection_parts import (
    AskDialog,
    ChangedKeyDialog,
    ImportDialog,
    ServerCard,
    ServerList,
    TrustDialog,
    account,
    ask_for_more,
    try_key,
    what_to_do,
)
from .ssh_config import hops, host_names, look_up, read_config
from .ssh_manager import (
    KNOWN_HOSTS_FILE,
    ConnectionProfile,
    HostKeyChanged,
    SSHConnection,
    SSHConnectionError,
    UnknownHostKey,
    trust_host_key,
)

try:
    import paramiko
except ImportError:  # (connecting then says so)
    paramiko = None

try:
    import keyring
except ImportError:  # (passwords and passphrases are then not remembered)
    keyring = None

KEYRING_SERVICE = "solarviewer-ssh"
NO_KEYRING = "Install the Python package keyring to have it remembered"
NO_PARAMIKO = capital(not_installed("paramiko"))

logger = logging.getLogger(__name__)

# [user@]host[:port]
_TARGET = re.compile(r"^(?:(?P<user>[^@\s:]+)@)?(?P<host>\[[^\]\s]+\]|[^@\s:]+)(?::(?P<port>\d+))?$")


def _keyring_get(name):
    if keyring is None:
        return None
    try:
        return keyring.get_password(KEYRING_SERVICE, name)
    except Exception as e:
        logger.warning(f"The system keyring could not be read: {e}")
        return None


def _keyring_set(name, secret):
    if keyring is None:
        return
    try:
        keyring.set_password(KEYRING_SERVICE, name, secret)
    except Exception as e:
        logger.warning(f"The system keyring did not take the password: {e}")


def _keyring_delete(name):
    if keyring is None:
        return
    try:
        keyring.delete_password(KEYRING_SERVICE, name)
    except Exception as e:  # (there was none, too)
        logger.info(f"Nothing was removed from the system keyring: {e}")


def _in_background(fn, *args):
    """``fn(*args)`` in a daemon thread: an SSH agent or a locked keyring may
    never answer, which must not hold up the window, nor its closing."""
    threading.Thread(target=fn, args=args, name="ssh-dialog", daemon=True).start()


def _agent_keys():
    """What the SSH agent holds as lines ("ssh-ed25519 · SHA256:… · comment"),
    or None without an agent."""
    if paramiko is None:
        return None
    import base64
    import hashlib

    agent = None
    try:
        agent = paramiko.Agent()
        lines = []
        for key in agent.get_keys():
            digest = base64.b64encode(hashlib.sha256(key.asbytes()).digest()).decode().rstrip("=")
            comment = getattr(key, "comment", "") or ""
            lines.append(" · ".join(p for p in (key.get_name(), f"SHA256:{digest[:12]}…", comment) if p))
        return lines
    except Exception:
        return None
    finally:
        if agent is not None:
            try:
                agent.close()
            except Exception:
                pass


def _default_key_path():
    """The user's own key file, or "" without one."""
    paths = [Path.home() / ".ssh" / name for name in ("id_ed25519", "id_ecdsa", "id_rsa")]
    return next((str(path) for path in paths if path.exists()), "")


class _Question:
    """What ``server`` asks while it is signed in to, besides a key or
    password: ``questions``, (question, whether what is typed shows), under
    ``text``. A thread waits for the answers."""

    def __init__(self, server, text, questions):
        self.server = server
        self.text = text
        self.questions = questions
        self.answers = None
        self.answered = threading.Event()


class _ConnectThread(QThread):
    """Connects with ``params`` (the form's), in a thread: connecting can take
    the whole timeout, longer over a stalled network. A test then finds the
    home folder (timing that round trip) and disconnects."""

    succeeded = pyqtSignal(object)  # the SSHConnection (a test: the home folder)
    failed = pyqtSignal(object)  # the exception (UnknownHostKey: to confirm)
    asked = pyqtSignal(object)  # a _Question

    def __init__(self, params, timeout, test):
        super().__init__()
        self.params = params
        self.timeout = timeout
        self.test = test
        self.rtt_ms = 0
        self.connection = SSHConnection()
        self._cancelled = False

    def run(self):
        connection = self.connection
        try:
            connection.connect(**self.params, timeout=self.timeout, ask=self._ask)
            if self.test:
                started = time.perf_counter()
                result = connection.get_home_directory()
                self.rtt_ms = int((time.perf_counter() - started) * 1000)
            else:
                result = connection
        except Exception as e:
            logger.info(f"Not connected to {self.params.get('host')}: {traceback.format_exc()}")
            connection.disconnect()
            if not self._cancelled:
                self.failed.emit(e)
            return
        if self.test or self._cancelled:
            connection.disconnect()
        if not self._cancelled:
            self.succeeded.emit(result)

    def _ask(self, server, text, questions):
        """The user's answers to what ``server`` asks, or None (in a thread of
        the connection, which waits for them)."""
        question = _Question(server, text, questions)
        self.asked.emit(question)
        while not question.answered.wait(0.1) and not self._cancelled:
            pass
        return question.answers

    def cancel(self):
        """Its result is not wanted: the connection is closed as soon as
        there is one, which ends a wait for the server. (Reaching the server
        cannot be interrupted; it takes at most the timeout.)"""
        self._cancelled = True
        threading.Thread(target=self._close, name="ssh-connect-cancel", daemon=True).start()

    def _close(self):
        while not self.isFinished():
            self.connection.abort()
            time.sleep(0.05)
        self.connection.disconnect()  # (made, and sent, just before cancel)


class ConnectionDialog(WorkWindow):
    """
    The window that connects to a server.

    Signals:
        connectionEstablished(SSHConnection): Emitted when connection succeeds
    """

    connectionEstablished = pyqtSignal(object)  # SSHConnection
    _agent_answered = pyqtSignal(object)  # what it holds (None: no agent)
    _keyring_answered = pyqtSignal(str, object)  # account, password or None
    _key_answered = pyqtSignal(str, str, str, bool)  # key file, what it is, why, remembered
    _config_answered = pyqtSignal(object, object)  # what was asked, a Target

    PROFILES_FILE = Path.home() / ".config" / "solarviewer" / "ssh_profiles.json"
    STATE_FILE = Path.home() / ".config" / "solarviewer" / "ssh_dialog.json"

    least = QSize(680, 440)
    # How it opens, beside its saved servers and without any: (the name its size is kept under, that size, the least)
    WITH_LIST = "connect", (860, 560), least
    ALONE = "connect/first", (600, 440), QSize(560, 400)

    # Connections being made, kept until their threads end (closing the
    # window does not wait for them)
    _running: set = set()
    # The connections made in this session: the card of a server that one of
    # them is still on says so, and a click on it signs in again as that one did
    _made = weakref.WeakSet()

    def __init__(self, parent=None):
        super().__init__(parent, "Connect to a server", "Connect", *self.WITH_LIST[:2])
        self._ssh_connection: Optional[SSHConnection] = None
        self._attempt: Optional[_ConnectThread] = None  # connecting now
        self._asking: Optional[AskDialog] = None  # with what the server asks
        self._profiles: List[ConnectionProfile] = []
        self._selected = -1  # the profile's index in _profiles, -1: a new server
        self._loading = False  # the form being filled: its changes are not edits
        self._host_typed = False  # Address was typed in since the form was filled
        self._last_host_text = ""
        # The passphrase of a key file, asked for on connect (this session),
        # and whether to remember it (None: the keyring has it)
        self._passphrase, self._passphrase_of, self._keep_passphrase = "", "", None
        self._by_key = False  # signing in with a key, not the password
        self._agent_lines = None  # what the agent holds (None: no agent)
        self._agent_known = False  # whether the agent was asked yet
        self._password_wanted = ""  # the keyring account being looked up
        # The account whose password came from the keyring, and whether it is
        # still the one in the field
        self._password_kept, self._password_filled = "", False
        self._after_keyring = None  # test or not, of the start that waits for it
        self._config_wanted = None  # what ~/.ssh/config is being asked about
        self._target_text = ""  # where it leads, as ~/.ssh/config has it
        self._config_keys = []  # the key files it names for the form's server
        self._gate = ""  # the servers it goes through, and
        self._usual_port = 22  # the port it has there
        self._key_state = ""  # of the key file typed: "missing", or what try_key says
        self._cards = []
        self._has_list = True  # the saved servers stand at the left
        self._list_used = False  # the arrows went through the list since it opened
        self._load_profiles()

        self.set_subject("Open images that are on another computer")
        self._build_servers()
        self._build_form()
        self.test_btn = self.add_action("Test connection", self._test_connection)
        self.test_btn.setToolTip("Sign in and out again, to see whether the server lets you in")
        self.main_button.setToolTip("Sign in, and look through the files of the server (Enter)")
        self._busy_timer = QTimer(self, interval=1000, timeout=self._say_how_long)
        self._busy_text, self._busy_since = "", 0.0

        self._agent_answered.connect(self._on_agent_answered)
        self._keyring_answered.connect(self._on_keyring_answered)
        self._key_answered.connect(self._on_key_answered)
        self._config_answered.connect(self._on_config_answered)
        self._show_servers()
        self._make_room_for_list()
        self._select_initial()
        _in_background(self._ask_agent)

    # ------------------------------------------------------------------ UI

    def _build_servers(self):
        """The left side: the saved servers."""
        self.left = QWidget()
        page = QVBoxLayout(self.left)
        page.setContentsMargins(SPACE_L, SPACE_M, 0, SPACE_L)
        page.setSpacing(SPACE_S)
        line = QHBoxLayout()
        line.setContentsMargins(0, 0, SPACE_L, 0)
        heading = QLabel("Saved servers")
        heading.setObjectName("Heading")
        line.addWidget(heading)
        line.addStretch()
        self.new_btn = quiet_button("New server", lambda: self._new_server())
        self.new_btn.setToolTip("Connect to a server that is not in the list")
        set_icon(self.new_btn, "plus")
        line.addWidget(self.new_btn)
        page.addLayout(line)

        self.rows_host = ServerList()
        self.rows_host.keyPressed.connect(self._on_list_key)
        self.rows_host.menuRequested.connect(self._open_menu)
        self.rows_host.focusChanged.connect(self._show_selected)
        self.rows_layout = QVBoxLayout(self.rows_host)
        self.rows_layout.setContentsMargins(0, 0, SPACE_L, 0)
        self.rows_layout.setSpacing(SPACE_XS)
        self.rows_scroll = ScrollPage(self.rows_host, fades="surface")
        page.addWidget(self.rows_scroll, 1)
        self.set_result(self.left)

    def _build_form(self):
        self.form_heading = ElidedLabel(role="Heading")
        self.form_heading.setFixedHeight(CONTROL_HEIGHT)  # (in line with "Saved servers", beside a button)
        self.what_it_is = hint(
            "You sign in as with ssh, and nothing has to be installed there. Then you choose images in a window like "
            "Open…, and only what you open is copied to this computer")
        top = QVBoxLayout()
        top.setSpacing(0)
        top.addWidget(self.form_heading)
        top.addWidget(self.what_it_is)
        self._blocks.insertLayout(0, top)
        left, _top, right, bottom = self._blocks.getContentsMargins()
        self._blocks.setContentsMargins(left, SPACE_M, right, bottom)

        self.host_edit = QLineEdit()
        self.host_edit.setPlaceholderText("server.institute.org")
        self.host_edit.setToolTip(
            "The address of the server (its name or IP address), or the name it has in ~/.ssh/config.\n"
            "Pasted as name@server:port, it fills in the name and the port as well"
        )
        self.add_row("Address", self.host_edit)
        self.username_edit = QLineEdit()
        self.username_edit.setPlaceholderText(getpass.getuser())
        self.username_edit.setToolTip(
            f"Your name on the server. Empty: the one that ~/.ssh/config has for it, or {getpass.getuser()}"
        )
        self.add_row("User name", self.username_edit)

        self.password_edit = QLineEdit()
        self.password_edit.setEchoMode(QLineEdit.Password)
        self.password_edit.setToolTip("Sent to the server only, once it has shown that it is the right one")
        self.keyring_status = ActivityLabel()
        self.keyring_status.label.setObjectName("Caption")
        self.keyring_status.hide()
        self.remember_box = QCheckBox("Remember it on this computer")
        self.remember_box.setEnabled(keyring is not None)
        self.remember_box.setToolTip(
            "Kept in the keyring of this computer once it has connected. Unticked, it is forgotten at once"
            if keyring is not None
            else NO_KEYRING
        )
        self.key_link = link_button("Use a key instead", lambda: self._use_key(), flush=True)
        self.password_label = self.add_row(
            "Password", self.password_edit, note=_column(self.keyring_status, self.remember_box, self.key_link)
        )

        self.key_path_edit = PathEdit()
        self.key_path_edit.setPlaceholderText("Any key of this computer")
        self.key_path_edit.setToolTip(
            "The private key, the file without .pub. It stays on this computer.\n"
            "Empty: the keys of the SSH agent are tried, and those in ~/.ssh"
        )
        browse = add_icon(self.key_path_edit, "folder-open", "Choose a key file")
        browse.triggered.connect(self._browse_key_file)
        self.key_status = ActivityLabel(label=WrappedLabel("", "Caption"))
        self.forget_link = link_button("Forget it", self._forget_passphrase, small=True)
        self.forget_link.setToolTip("Remove the passphrase from the keyring of this computer")
        self.forget_link.hide()
        self.password_link = link_button("Use the password instead", lambda: self._use_password(), flush=True)
        self.key_label = self.add_row(
            "Key", self.key_path_edit, note=_column(_beside(self.key_status, self.forget_link), self.password_link)
        )
        self._key_timer = QTimer(self, singleShot=True, interval=250)  # (a path being typed is looked at when it rests)
        self._key_timer.timeout.connect(self._look_at_key)

        self.change_label = WrappedLabel("", "Caption")
        self.keep_link = link_button("Keep both", self._keep_both, small=True)
        self.keep_link.setToolTip("Save this server as another one, and leave that one as it is")
        self.change_note = _beside(self.change_label, self.keep_link)
        self.change_note.hide()
        self._blocks.insertWidget(2, self.change_note)

        self.more = self.add_block("Port, gateway and name", "more")
        self.port_edit = QLineEdit()
        self.port_edit.setToolTip("Empty: the port that ~/.ssh/config has for the server, or 22, the usual one")
        self.port_edit.setFixedWidth(72)
        self.more.add_row("Port", _beside(self.port_edit, stretch=1))
        self.gateway_label = ElidedLabel(role="Label")
        self.more.add_row("Gateway", self.gateway_label, note=WrappedLabel(
            "A server on the way to this one. Name it in ~/.ssh/config, as ProxyJump.",
            "Hint",
        ))
        self.name_edit = QLineEdit()
        self.name_edit.setToolTip("What the server is called among the saved ones")
        self.save_box = QCheckBox("Save this server")
        self.save_box.setChecked(True)
        self.save_box.setToolTip("Kept among the saved servers once it has connected: then a click connects again")
        self.more.add_row("Name", self.name_edit, note=self.save_box)
        self.import_link = link_button("Add servers of ~/.ssh/config…", lambda: self._import_ssh_config(), flush=True)
        self.import_link.setToolTip("Choose servers of ~/.ssh/config to add to the saved ones")
        self.more.body.addWidget(self.import_link, 0, Qt.AlignLeft)
        self.import_link.setVisible((Path.home() / ".ssh" / "config").exists())  # (in its place: before, it is a window for a moment)

        self._config_timer = QTimer(self, singleShot=True, interval=250)
        self._config_timer.timeout.connect(self._look_in_config)
        # Edits: parse a pasted target, follow the address, clear what was said
        self.host_edit.textEdited.connect(self._on_host_edited)
        self.host_edit.editingFinished.connect(self._parse_target)
        self.key_path_edit.textChanged.connect(self._on_key_path_changed)
        self.password_edit.textEdited.connect(self._on_password_typed)
        for edit in (
            self.host_edit, self.port_edit, self.username_edit,
            self.key_path_edit, self.password_edit, self.name_edit,
        ):
            edit.textChanged.connect(self._on_edited)
        for edit in (self.host_edit, self.port_edit, self.username_edit):
            edit.textChanged.connect(self._on_server_changed)
        self.remember_box.toggled.connect(self._on_remember_toggled)
        self.save_box.toggled.connect(self._on_edited)

    def showEvent(self, event):
        super().showEvent(event)
        if not event.spontaneous():  # (not back from the taskbar)
            self._show_selected()
            self._put_focus()

    def _put_focus(self):
        """The keyboard where something is still to be typed, else on the
        servers, whose arrows choose and Enter connects, or on Connect."""
        why, field, _wrong = self._what_is_missing()
        if why:
            field.setFocus()
        elif self._profiles:
            self.rows_host.setFocus()
        else:
            self.main_button.setFocus()

    # ---------------------------------------------------- the saved servers

    def _live(self, profile):
        """A connection of this session to ``profile``'s server, signed in as
        its user, that is still there, or None."""
        return next((c for c in ConnectionDialog._made if c.is_connected() and self._is_server(c.connect_params, profile)), None)

    def _signed_in(self):
        """The connection of this session that is still there to the server in the
        form, as long as that is as it was saved: who connects to it again, with a
        click, Enter or the button, signs in as that one did and types nothing."""
        if self._selected < 0 or self.password_edit.text():
            return None
        profile = self._profiles[self._selected]
        by_key = profile.auth_type != "password"
        if self._by_key != by_key or (by_key and self.key_path_edit.text().strip() != profile.key_path):
            return None
        return self._live(profile) if self._is_server(self._form_server(), profile) else None

    def _profile_state(self, profile):
        """"connected" while a connection of this session to that server and
        user is open, "failed" if the last attempt was, else "idle"."""
        if self._live(profile) is not None:
            return "connected"
        return "failed" if profile.last_failed else "idle"

    @staticmethod
    def _is_server(params, profile):
        """Whether ``params`` (host, port, username) are ``profile``'s server
        and user."""
        def same(host, port, user):
            return host.strip().lower(), port or 22, user or ""

        return same(params.get("host") or "", params.get("port"), params.get("username")) == same(
            profile.host, profile.port, profile.username
        )

    def _show_servers(self):
        """The cards of the saved servers, made anew."""
        while self.rows_layout.count():
            item = self.rows_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                discard(widget)
        self._cards = []
        for i, profile in enumerate(self._profiles):
            card = ServerCard(i, profile, self._profile_state(profile))
            card.chosen.connect(self._on_card)
            card.editRequested.connect(self._edit_profile)
            card.renameRequested.connect(self._rename_profile)
            card.duplicateRequested.connect(self._duplicate_profile)
            card.deleteRequested.connect(self._delete_profile)
            card.copyRequested.connect(self._copy_ssh_command)
            self.rows_layout.addWidget(card)
            self._cards.append(card)
        self.rows_layout.addStretch()
        self.rows_host.setFocusPolicy(Qt.StrongFocus if self._profiles else Qt.NoFocus)
        self._show_selected()

    def _make_room_for_list(self):
        """The saved servers stand at the left once there are some. Without any the form is
        all there is."""
        some = bool(self._profiles)
        if some != self._has_list:
            self._has_list = some
            self.show_result(some)
            self._size_as_left(*(self.WITH_LIST if some else self.ALONE))
        self.what_it_is.setVisible(not some)

    def _show_selected(self):
        """Mark the server in the form, and have it in view."""
        for card in self._cards:
            card.set_selected(card.index == self._selected, self.rows_host.hasFocus())
        if 0 <= self._selected < len(self._cards):
            self.rows_layout.activate()
            self.rows_scroll.ensureWidgetVisible(self._cards[self._selected], 0, 0)

    def _on_card(self, index):
        """A click on a card: connect to it."""
        if self._attempt is not None:
            return
        self.rows_host.setFocus()
        self._select(index)
        self._connect()

    def _edit_profile(self, index):
        self._select(index)
        self.host_edit.setFocus()
        self.host_edit.selectAll()

    def _new_server(self):
        self._select(-1)
        self.host_edit.setFocus()

    def _on_list_key(self, key):
        last = len(self._profiles) - 1
        self._list_used = True
        if key == Qt.Key_F2 and self._selected >= 0:
            self._rename_profile(self._selected)
        elif key == Qt.Key_Delete and self._selected >= 0:
            self._delete_profile(self._selected)
        elif key in (Qt.Key_Up, Qt.Key_Down, Qt.Key_Home, Qt.Key_End):
            below = {
                Qt.Key_Up: self._selected - 1 if self._selected >= 0 else last,
                Qt.Key_Down: self._selected + 1, Qt.Key_Home: 0, Qt.Key_End: last,
            }[key]
            index = max(0, min(last, below))
            if index != self._selected:
                self._select(index)

    def _open_menu(self):
        if self._selected >= 0:
            self._cards[self._selected].open_menu()

    def _select_initial(self):
        last = self._load_state().get("last_profile")
        index = next((i for i, p in enumerate(self._profiles) if p.name == last), -1)
        self._select(index)

    def _select(self, index):
        """Load profile ``index`` (-1: a new server) into the form."""
        if self._attempt is not None:
            return
        self._selected = index
        self._end_keyring_wait()
        self._loading = True
        try:
            self._fill(self._profiles[index] if index >= 0 else None)
        finally:
            self._loading = False
        self.banner.hide()
        self._show_selected()
        self._update_change_note()
        self._on_server_changed()
        self._look_in_config()  # (at once: nothing is being typed)
        self._show_keys()
        self._refresh()

    def _new_way(self):
        """How a new server is signed in to: with the password, which a student has,
        or as the saved server used last, by somebody who signs in with keys."""
        last = max(self._profiles, key=lambda profile: profile.last_used, default=None)
        if last is None or last.auth_type == "password":
            return "password", ""
        return last.auth_type, last.key_path

    def _fill(self, profile):
        """The form of ``profile``, or an empty one without."""
        if profile is None:
            way, key_path = self._new_way()
            profile = ConnectionProfile(name="", host="", auth_type=way, key_path=key_path)
        self.form_heading.setFullText(profile.name or "New server")
        self.host_edit.setText(profile.host)
        self.port_edit.setText(str(profile.port) if profile.port else "")
        self.username_edit.setText(profile.username)
        self.key_path_edit.setText(profile.key_path if profile.auth_type == "key" else "")
        self._host_typed = False
        self.password_edit.clear()
        self._password_kept, self._password_filled = "", False
        self.remember_box.setChecked(False)
        self.name_edit.setText(profile.name)
        self.name_edit.setEnabled(True)
        for edit in (self.host_edit, self.username_edit, self.name_edit):
            edit.setCursorPosition(0)  # (a long one from its start)
        self.save_box.setChecked(True)
        self._set_way(profile.auth_type != "password")
        if profile.name and profile.auth_type == "password" and keyring is not None:
            self._password_wanted = self._password_account(profile.username, profile.host, profile.port)
            self._show_keyring_wait()
            _in_background(self._ask_keyring, self._password_wanted)

    def _ask_keyring(self, account):
        """(In a thread.)"""
        saved = _keyring_get(account)
        self._tell("_keyring_answered", account, saved)

    def _tell(self, signal, *args):
        """Emit the ``signal`` of that name, from a thread that may have
        outlived the window."""
        try:
            getattr(self, signal).emit(*args)
        except RuntimeError:
            pass

    def _show_keyring_wait(self):
        self.keyring_status.start("Looking in the keyring…")
        self.keyring_status.show()

    def _end_keyring_wait(self):
        self._password_wanted = ""
        self._after_keyring = None
        self.keyring_status.stop()
        self.keyring_status.hide()

    def _on_keyring_answered(self, account, saved):
        if account != self._password_wanted:
            return
        test = self._after_keyring
        self._end_keyring_wait()
        if saved and not self.password_edit.text():
            self._loading = True
            try:
                self.password_edit.setText(saved)
                self._password_kept, self._password_filled = account, True
                self.remember_box.setChecked(True)
            finally:
                self._loading = False
        if test is not None:
            self._job_over()
            self._start(test)
            return
        self._refresh()
        if not saved and not self._list_used and self.focusWidget() in (self.main_button, self.rows_host):
            self._put_focus()
        elif saved and self.password_edit.hasFocus():
            self.password_edit.selectAll()  # (to be typed over)

    # ------------------------------------------------------ how to sign in

    def _ask_agent(self):
        """(In a thread.)"""
        self._tell("_agent_answered", _agent_keys())

    def _on_agent_answered(self, lines):
        self._agent_lines = lines
        self._agent_known = True
        self._show_keys()

    def _auth(self):
        """How the form signs in, as it is saved: "password", "key" (with the
        file named) or "agent" (with any key of this computer)."""
        if not self._by_key:
            return "password"
        return "key" if self.key_path_edit.text().strip() else "agent"

    def _set_way(self, by_key):
        """Sign in with a key, or with the password."""
        self._by_key = by_key
        self.show_row(self.password_label, not by_key)
        self.show_row(self.key_label, by_key)

    def _set_auth(self, auth):
        """As ``_auth`` gives it. (A key file not named is the usual one, if there is one.)"""
        self._set_way(auth != "password")
        if auth == "agent":
            self.key_path_edit.setText("")
        elif auth == "key" and not self.key_path_edit.text():
            self.key_path_edit.setText(_default_key_path())
        self._on_edited()
        self._show_keys()

    def _use_key(self):
        """"Use a key instead": the keys of this computer, or its key file if
        there is no agent that holds them."""
        self._set_auth("agent" if self._agent_lines or not self._agent_known else "key")
        self.key_path_edit.setFocus()

    def _use_password(self):
        self._set_auth("password")
        self.password_edit.setFocus()

    def _on_key_path_changed(self, _text):
        self._key_state = ""
        self._key_timer.start()

    def _key_path(self):
        return os.path.expanduser(self.key_path_edit.text().strip())

    def _show_keys(self):
        """What signing in with a key takes, under its field."""
        if not self._by_key:
            return
        if self._key_path():
            self._look_at_key()
            return
        self.forget_link.hide()
        label = self.key_status.label
        if not self._agent_known:
            self.key_status.start("Looking for keys…")
            set_tone(label, None)
            return
        lines = self._agent_lines or []
        named = [os.path.basename(key) for key in self._config_keys]
        usual = _default_key_path()
        tried = [f"{counted(len(lines), 'key')} of the SSH agent"] if lines else []
        tried += [f"{key}, of ~/.ssh/config" for key in named]
        tried += [f"~/.ssh/{os.path.basename(usual)}"] if usual else []
        self.key_status.stop("Tried: " + ", ".join(tried) if tried else "No key was found on this computer.")
        label.setToolTip("\n".join([
            *lines,
            "A key that is locked with a passphrase is only tried when the SSH agent holds it,\n"
            "or when it is chosen here",
        ]))
        set_tone(label, None if tried else "warning")

    def _look_at_key(self):
        """Find out, in a thread, whether the key file is locked and its
        passphrase remembered, to say under it what connecting will take."""
        self._key_timer.stop()
        path = self._key_path()
        if not path:
            self._show_keys()
            return
        self.key_status.stop("")
        self.key_status.label.setToolTip("")
        set_tone(self.key_status.label, None)
        self.forget_link.hide()
        if self._by_key and paramiko is not None:
            _in_background(self._ask_key, path)

    def _ask_key(self, path):
        """(In a thread.)"""
        if not os.path.isfile(path):
            self._tell("_key_answered", path, "missing", "There is no such file.", False)
            return
        state, why = try_key(path)
        kept = state == "locked" and bool(_keyring_get(f"key:{path}"))
        self._tell("_key_answered", path, state, why, kept)

    def _on_key_answered(self, path, state, why, kept):
        if path != self._key_path():
            return
        self._key_state = state
        text = {
            "open": "It opens without a passphrase.",
            "locked": "Its passphrase is remembered on this computer." if kept
            else "Its passphrase is asked for when you connect.",
        }.get(state, why if state in ("missing", "unusable") else "")
        self.key_status.stop(text)
        set_tone(self.key_status.label, "error" if state in ("missing", "unusable") else None)
        self.forget_link.setVisible(state == "locked" and kept)
        self._refresh()

    def _forget_passphrase(self):
        path = self._key_path()
        _in_background(_keyring_delete, f"key:{path}")
        self._passphrase = ""
        self._on_key_answered(path, "locked", "", False)

    def _browse_key_file(self):
        path = self._key_path()
        start = path if os.path.exists(path) else str(Path.home() / ".ssh")
        path, _ = QFileDialog.getOpenFileName(self, "Choose the private key", start, "All files (*)")
        if path:
            self.key_path_edit.setText(path)

    # -------------------------------------------------------- form events

    def _on_host_edited(self, text):
        """A paste (many characters at once) of user@host:port is split."""
        self._host_typed = True
        previous, self._last_host_text = self._last_host_text, text
        if abs(len(text) - len(previous)) > 1 and ("@" in text or ":" in text):
            self._parse_target()

    def _parse_target(self):
        """Split user@host:port in Address into the three fields. (Of a saved
        server that has a user in its address as well, the User name counts.)"""
        text = self.host_edit.text().strip()
        match = _TARGET.match(text)
        if not match or (
            match.group("user") is None and match.group("port") is None and not text.startswith("[")
        ):
            return
        typed = self._host_typed
        self.host_edit.blockSignals(True)
        self.host_edit.setText(match.group("host").strip("[]"))  # ([::1]: an IPv6 address)
        self.host_edit.blockSignals(False)
        if match.group("user") and (typed or not self.username_edit.text().strip()):
            self.username_edit.setText(match.group("user"))
        if match.group("port"):
            self.port_edit.setText(match.group("port"))
        self._host_typed = False
        self._on_server_changed()
        self._on_edited()

    def _on_edited(self, *_):
        """Any change after a test, or a failure, clears what was said of it."""
        if self._loading:
            return
        if self._attempt is None:
            self.banner.hide()
        self.name_edit.setEnabled(self.save_box.isChecked())
        self._update_change_note()
        self._refresh()

    def _on_server_changed(self, *_):
        """Another host, port or user: the password the keyring gave for the
        last one is not for it, and ~/.ssh/config may know it."""
        if self._loading:
            return
        self._target_text = ""
        if self._password_filled:
            self._loading = True
            try:
                self.password_edit.clear()
                self.remember_box.setChecked(False)
            finally:
                self._loading = False
            self._password_filled, self._password_kept = False, ""
        self.name_edit.setPlaceholderText(self._saved_as()[0] if self.host_edit.text().strip() else "Its address")
        if self.host_edit.text().strip():
            self._config_timer.start()
        else:
            self._look_in_config()

    def _on_password_typed(self, _text):
        self._password_filled = False  # (the keyring's until now)

    def _on_remember_toggled(self, on):
        """Unticked, it is forgotten at once, whatever is connected to next."""
        if self._loading:
            return
        if not on and self._password_kept:
            _in_background(_keyring_delete, self._password_kept)
            self._password_kept = ""
        self._on_edited()

    def _look_in_config(self):
        """Ask ~/.ssh/config, in a thread, where the form leads (it may have
        a name looked up on the network)."""
        self._config_timer.stop()
        host = self.host_edit.text().strip()
        if not host or not _TARGET.match(host):
            self._config_wanted = None
            self._show_target("")
            return
        self._config_wanted = (host.rsplit("@", 1)[-1], self._port_value(), self.username_edit.text().strip())
        _in_background(self._ask_config, self._config_wanted)

    def _ask_config(self, asked):
        """(In a thread.)"""
        plain = target = None
        try:
            plain = target = look_up("", *asked)
            target = look_up(read_config(), *asked)
        except Exception as e:  # (connecting ignores it too)
            logger.info(f"~/.ssh/config not used: {e}")
        self._tell("_config_answered", asked, (target, target != plain))

    def _on_config_answered(self, asked, answer):
        target, from_config = answer
        if asked != self._config_wanted or target is None:
            return
        gate = ""
        if target.jump:
            with contextlib.suppress(ValueError):
                gate = ", ".join(name for name, _port, _user in hops(target.jump))
        elif target.command:
            gate = "its ProxyCommand"
        text = "Connects to " + account(target.hostname, target.port, target.user or getpass.getuser())
        if gate:
            text += f" through {gate}"
        elif from_config:
            text += ", as ~/.ssh/config says"
        self._show_target(text, target, gate)

    def _show_target(self, text, target=None, gate=""):
        """Where the address leads, with what ~/.ssh/config adds."""
        self._target_text = text
        self._usual_port = target.port if target else 22
        self.port_edit.setPlaceholderText(str(self._usual_port))
        self.username_edit.setPlaceholderText((target and target.user) or getpass.getuser())
        self._config_keys = target.keys if target else []
        self._gate = gate
        self.gateway_label.setFullText(gate or "None")
        if self._by_key and not self._key_path():
            self._show_keys()
        self._refresh()

    # ---------------------------------------------- what the foot says of it

    def _what_is_missing(self, test=False):
        """(why connecting cannot be begun, the field it is about, whether what
        is in it is wrong), of the form as it is; "" for the first if it can."""
        host = self.host_edit.text().strip()
        if not host:
            return "Type the address of the server first", self.host_edit, False
        if not _TARGET.match(host):
            return "This is not an address like server.institute.org", self.host_edit, True
        if self.port_edit.text().strip() and self._port_value() is None:
            return "The port is a number from 1 to 65535", self.port_edit, True
        if self._by_key and self._key_path() and self._key_state in ("missing", "unusable"):
            return "This key cannot be used", self.key_path_edit, True
        if not (self._by_key or self.password_edit.text() or self._password_wanted or self._signed_in()):
            return "Type the password", self.password_edit, False
        if not test and self.save_box.isChecked() and self.name_edit.text().strip():
            name, index = self._saved_as()
            if any(p.name == name for i, p in enumerate(self._profiles) if i != index):
                return "Another saved server has this name", self.name_edit, True
        return "", None, False

    def _refresh(self):
        """Say in the foot where connecting leads, or what is missing for it."""
        why, field, wrong = self._what_is_missing()
        for edit in (self.host_edit, self.port_edit, self.key_path_edit, self.name_edit):
            tone = "error" if wrong and edit is field else None
            if edit.property("tone") != tone:
                set_tone(edit, tone)
        port = self._port_value() or self._usual_port
        self.more.set_aside("with a gateway" if self._gate else f"port {port}")
        self.more.aside.setToolTip(f"Port {port}, through {self._gate}" if self._gate else "")
        self.password_edit.setPlaceholderText("Signed in: not needed again" if self._signed_in() else "")
        self.test_btn.setEnabled(not self._what_is_missing(test=True)[0])
        if why:
            self.cannot(why)
        else:
            self.will(self._target_text or "Connects to " + account(
                self.host_edit.text().strip(), port, self.username_edit.text().strip()
            ))

    def _validate(self, test=False):
        """Whether connecting can begin; if not, the keys go to what is missing."""
        why, field, _wrong = self._what_is_missing(test)
        self._refresh()
        if why:
            if field in (self.port_edit, self.name_edit):
                self.more.put_open(True)
            field.setFocus()
        return not why

    # ----------------------------------------------------------- profiles

    def _load_profiles(self):
        """Load saved connection profiles."""
        self._profiles = []
        if not self.PROFILES_FILE.exists():
            return
        fields = {f.name for f in dataclasses.fields(ConnectionProfile)} - {"password"}
        try:
            with open(self.PROFILES_FILE, "r") as f:
                data = json.load(f)
        except OSError as e:
            logger.warning(f"Saved servers not read: {e}")
            return
        except ValueError as e:  # (a slip in editing it, say)
            aside = self.PROFILES_FILE.with_name(self.PROFILES_FILE.name + ".damaged")
            logger.warning(f"Saved servers not read, the file is kept as {aside}: {e}")
            with contextlib.suppress(OSError):  # (the next server saved writes a new one)
                os.replace(self.PROFILES_FILE, aside)
            return
        for entry in data if isinstance(data, list) else ():
            try:
                profile = ConnectionProfile(**{k: v for k, v in entry.items() if k in fields})
            except (TypeError, AttributeError) as e:  # (the others are still good)
                logger.warning(f"Passing over a saved server that is not one: {e}")
                continue
            if profile.auth_type == "key" and not profile.key_path:
                profile.auth_type = "agent"  # (it used the agent or default keys)
            self._profiles.append(profile)

    def _save_profiles(self):
        """Save connection profiles to disk (never their passwords)."""
        data = []
        for p in self._profiles:
            d = dataclasses.asdict(p)
            d.pop("password", None)
            data.append(d)
        self._write(self.PROFILES_FILE, data)

    @staticmethod
    def _write(path, data):
        """Write ``data`` as the JSON file at ``path``, which only the user
        can read. (A full disk leaves the last one whole, and no connection
        lost.)"""
        partial = path.with_name(path.name + ".part")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
                json.dump(data, f, indent=2)
            os.replace(partial, path)
        except OSError as e:
            logger.warning(f"Saved servers not written: {e}")

    def _load_state(self):
        try:
            with open(self.STATE_FILE, "r") as f:
                state = json.load(f)
        except (OSError, ValueError):
            return {}
        return state if isinstance(state, dict) else {}

    def _save_state(self, **state):
        self._write(self.STATE_FILE, {**self._load_state(), **state})

    @staticmethod
    def _password_account(username, host, port):
        return f"{username or getpass.getuser()}@{host}:{port or 22}"

    def _port_value(self):
        """The port typed, or None: ~/.ssh/config's, or 22."""
        text = self.port_edit.text().strip()
        return int(text) if text.isdigit() and 1 <= int(text) <= 65535 else None

    def _form_server(self):
        return {
            "host": self.host_edit.text().strip(),
            "port": self._port_value(),
            "username": self.username_edit.text().strip(),
        }

    def _saved_as(self):
        """(name, index) that the form's server is saved as: the one chosen
        in the list; for a new connection, the one of its name if that is the
        same server and user, else a new one (-1), which gets a name of its
        own if none is typed."""
        typed, host = self.name_edit.text().strip(), self.host_edit.text().strip()
        if self._selected >= 0:
            return typed or self._profiles[self._selected].name, self._selected
        server = self._form_server()
        name = typed or host
        index = next((i for i, p in enumerate(self._profiles) if p.name == name), -1)
        if index >= 0 and self._is_server(server, self._profiles[index]):
            return name, index
        if index >= 0 and not typed:
            user = server["username"]
            name = self._free_name(f"{host} ({user})" if user else host)
        return name, -1

    def _free_name(self, name):
        names = {p.name for p in self._profiles}
        free, n = name, 2
        while free in names:
            free, n = f"{name} {n}", n + 1
        return free

    def _update_change_note(self):
        """Say that connecting changes the saved server chosen into another."""
        changed = (
            self._selected >= 0
            and bool(self.host_edit.text().strip())
            and self.save_box.isChecked()
            and not self._is_server(self._form_server(), self._profiles[self._selected])
        )
        if changed:
            old = self._profiles[self._selected]
            self.change_label.setText(
                f"Connecting replaces {account(old.host, old.port, old.username)} in “{old.name}”."
            )
        self.change_note.setVisible(changed)

    def _keep_both(self):
        """The form's server is a new one: the saved one stays as it is."""
        self._selected = -1
        self.name_edit.clear()
        self._show_selected()
        self._on_server_changed()
        self._on_edited()

    def _create_profile(self, name, previous=None) -> ConnectionProfile:
        """A profile from the form's values."""
        return ConnectionProfile(
            name=name,
            host=self.host_edit.text().strip(),
            port=self._port_value() or 0,
            username=self.username_edit.text().strip(),
            auth_type=self._auth(),
            key_path=self.key_path_edit.text().strip() if self._auth() == "key" else "",
            last_used=previous.last_used if previous else 0.0,
            last_failed=previous.last_failed if previous else False,
        )

    def _save_form_profile(self):
        """Save or update the profile the form describes."""
        name, index = self._saved_as()
        if index >= 0:
            self._profiles[index] = self._create_profile(name, self._profiles[index])
        else:
            self._profiles.append(self._create_profile(name))
            index = len(self._profiles) - 1
        self._selected = index
        self._save_profiles()

    def _rename_profile(self, index):
        profile = self._profiles[index]
        others = {p.name for p in self._profiles if p is not profile}

        def check(texts):
            name = texts[0].strip()
            if not name:
                return "Type a name."
            return "Another saved server has this name." if name in others else ""

        dialog = AskDialog("Rename", f"Rename “{profile.name}”", "", "Rename", [("", profile.name, False)], check, parent=self)
        if dialog.exec_() != QDialog.Accepted:
            return
        name = dialog.texts()[0].strip()
        if self._load_state().get("last_profile") == profile.name:
            self._save_state(last_profile=name)
        if index == self._selected:
            self._loading = True
            self.name_edit.setText(name)
            self._loading = False
            self.form_heading.setFullText(name)
        profile.name = name
        self._save_profiles()
        self._show_servers()

    def _duplicate_profile(self, index):
        copy = dataclasses.replace(self._profiles[index], last_used=0.0, last_failed=False)
        copy.name = self._free_name(f"{copy.name} copy")
        self._profiles.insert(index + 1, copy)
        self._save_profiles()
        self._selected = -1  # (the cards are made anew)
        self._show_servers()
        self._select(index + 1)

    def _delete_profile(self, index):
        profile = self._profiles[index]
        secret = self._secret_of(profile)
        others = [p for i, p in enumerate(self._profiles) if i != index]
        if secret in map(self._secret_of, others):
            secret = ""  # (another saved server signs in with it)
        what = {"password": "password", "key": "passphrase"}.get(profile.auth_type)
        if not ask(
            self,
            f"Delete “{profile.name}”?",
            "It is removed from the saved servers."
            + (f" Its {what}, if it is remembered on this computer, is forgotten too." if secret else ""),
            "Delete",
        ):
            return
        if secret:
            _in_background(_keyring_delete, secret)
        del self._profiles[index]
        self._save_profiles()
        chosen = self._selected
        self._selected = -1 if index == chosen else chosen - (index < chosen)
        self._show_servers()
        self._make_room_for_list()
        if index == chosen:
            self._select(min(index, len(self._profiles) - 1))

    def _secret_of(self, profile):
        """The name in the keyring of what ``profile`` signs in with, or ""."""
        if keyring is None:
            return ""
        if profile.auth_type == "password":
            return self._password_account(profile.username, profile.host, profile.port)
        if profile.auth_type == "key":
            return f"key:{os.path.expanduser(profile.key_path)}"
        return ""

    def _copy_ssh_command(self, index):
        p = self._profiles[index]
        parts = ["ssh"]
        if p.port:
            parts += ["-p", str(p.port)]
        if p.auth_type == "key" and p.key_path:
            parts += ["-i", os.path.expanduser(p.key_path)]
        parts.append(f"{p.username + '@' if p.username else ''}{p.host.rsplit('@', 1)[-1]}")
        command = shlex.join(parts)
        QApplication.clipboard().setText(command)
        toast(self, "Command copied", command)

    def _import_ssh_config(self):
        """Add hosts of ~/.ssh/config, by their names there: what the file
        says of them it goes on saying."""
        try:
            hosts = run_in_thread(self, "Reading ~/.ssh/config…", self._config_hosts)
        except Cancelled:
            return
        except Exception as e:
            self.banner.say(f"~/.ssh/config could not be read: {why_failed(e)}.", "error")
            return
        known = {p.name for p in self._profiles} | {p.host for p in self._profiles}
        new = [target for target in hosts if target.name not in known]
        if not new:
            self.banner.say(
                "All the servers of ~/.ssh/config are saved already." if hosts else "~/.ssh/config names no server.",
                "info",
            )
            return
        dialog = ImportDialog(
            [(t.name, account(t.hostname, t.port, t.user) + (f" through {t.jump}" if t.jump else "")) for t in new],
            self,
        )
        if dialog.exec_() != QDialog.Accepted:
            return
        chosen = set(dialog.chosen())
        for target in new:
            if target.name in chosen:
                key = target.keys[0] if target.keys else ""
                self._profiles.append(ConnectionProfile(
                    name=target.name, host=target.name, auth_type="key" if key else "agent", key_path=key,
                ))
        self._save_profiles()
        self._show_servers()
        self._make_room_for_list()

    @staticmethod
    def _config_hosts():
        """(In a thread.) The servers that ~/.ssh/config names, as Targets."""
        text = read_config()
        return [look_up(text, name) for name in host_names(text)] if text else []

    # ------------------------------------------------------------- the job

    def _begin(self, text):
        """The foot says ``text``, and how long it takes, until ``_job_over``."""
        self._busy_text, self._busy_since = text, time.monotonic()
        self.start_job(text, self._stop_attempt)
        self._busy_timer.start()

    def _say_how_long(self):
        self.job_says(waited(self._busy_text, self._busy_since))

    def _job_over(self):
        self._busy_timer.stop()
        super()._job_over()

    def _lock(self, locked):
        super()._lock(locked)
        self.left.setEnabled(not locked)

    def work_to_stop(self):
        return ""  # (connecting loses nothing when it is stopped)

    def go(self):
        """The main button, and Enter."""
        self._connect()

    # ------------------------------------------------------------ connect

    def _get_connection_params(self) -> dict:
        """Get connection parameters from form."""
        params = {k: v for k, v in self._form_server().items() if v}
        auth = self._auth()
        if auth == "password":
            params["password"] = self.password_edit.text()
        elif auth == "key":
            params["key_path"] = self._key_path()
            if self._passphrase and self._passphrase_of == params["key_path"]:
                params["passphrase"] = self._passphrase
        return params

    def show_server(self, params):
        """Fill in the server of ``params`` (as SSHConnection.connect_params
        gives them): the saved one, if it is signed in to in that way."""
        def key(profile):
            return os.path.expanduser(profile.key_path) if profile.auth_type == "key" else ""

        self._select(next(
            (i for i, p in enumerate(self._profiles)
             if self._is_server(params, p) and key(p) == (params.get("key_path") or "")), -1
        ))
        if self._selected >= 0:
            return
        self._loading = True
        try:
            self.form_heading.setFullText(params.get("host") or "New server")
            self.host_edit.setText(params.get("host") or "")
            self.port_edit.setText(str(int(params["port"])) if params.get("port") else "")
            self.username_edit.setText(params.get("username") or "")
            # (a password is typed again: this one may be what was refused)
            way = "password" if params.get("password") else "key" if params.get("key_path") else "agent"
            self.key_path_edit.setText(params.get("key_path") or "")
            self._set_way(way != "password")
            self.save_box.setChecked(False)
        finally:
            self._loading = False
        self.name_edit.setEnabled(False)
        self._on_server_changed()
        self._look_in_config()
        self._show_keys()
        self._refresh()

    def show_address(self, address):
        """Fill in the server at ``address`` ("me@server:2222"): the saved one, if there is one.
        What it is connecting to stays until that is over."""
        if self._job:
            return
        self._select(next(
            (i for i, p in enumerate(self._profiles) if account(p.host, p.port, p.username) == address), -1))
        if self._selected < 0:
            self.host_edit.setText(address)
            self._on_host_edited(address)

    def connect_to(self, params):
        """Fill in ``params`` (host, port, username, key_path) and connect
        straight away."""
        self.show_server(params)
        self._connect()

    def sign_in_again(self, connection):
        """Show the server of ``connection``, which refused its login when it
        was to be made again, and why."""
        if self._attempt is None:
            self.show_server(connection.connect_params)
            self._put_focus()
            self._show_failure(connection.login_refused, connection.connect_params, connection.timeout)

    def _test_connection(self):
        """Test the connection without closing the window."""
        self._start(test=True)

    def _connect(self):
        """Establish connection and close window."""
        if self._attempt is None:
            self._start(test=False)

    def _unlock_key(self, path):
        """Whether the key file at ``path`` can be signed in with: with its
        passphrase, if it has one: the one typed before, the keyring's, or
        asked for until it opens the key. (A wrong one sent on would only have
        the login fail, and the server's keys tried for nothing.)"""
        name = os.path.basename(path)
        if self._passphrase_of != path:
            self._passphrase, self._passphrase_of, self._keep_passphrase = "", path, None
        state, why = run_in_thread(self, f"Reading {name}…", try_key, path, self._passphrase)
        if state == "unusable":
            self._on_key_answered(path, state, why, False)
        if state in ("open", "unusable"):
            return state == "open"
        kept = run_in_thread(self, "Looking in the keyring…", _keyring_get, f"key:{path}")
        if kept and run_in_thread(self, f"Reading {name}…", try_key, path, kept)[0] == "open":
            self._passphrase, self._keep_passphrase = kept, None
            return True
        return self._ask_passphrase(path, outdated=bool(kept))

    def _ask_passphrase(self, path, outdated=False):
        """Ask for the passphrase of the key file at ``path``; ``outdated``:
        the one in the keyring no longer opens it."""
        name = os.path.basename(path)

        def check(texts):
            if not texts[0]:
                return "Type the passphrase."
            try:
                state, _why = run_in_thread(dialog, f"Reading {name}…", try_key, path, texts[0])
            except Cancelled:
                return "It was not tried: reading the key was stopped."
            return "" if state == "open" else "This is not the passphrase of the key."

        dialog = AskDialog(
            "Passphrase", f"The key {name} is locked",
            "It opens with the passphrase that was given to it when it was made.",
            "Unlock", [("", "", True)], check, "Remember it on this computer", parent=self,
        )
        dialog.edits[0].setPlaceholderText("Passphrase")
        dialog.edits[0].setAccessibleName(f"Passphrase of {name}")
        if keyring is None:
            dialog.remember_box.setChecked(False)
            dialog.remember_box.setEnabled(False)
            dialog.remember_box.setToolTip(NO_KEYRING)
        if outdated:
            dialog.say("The passphrase remembered for it no longer opens it.")
        if dialog.exec_() != QDialog.Accepted:
            raise Cancelled()
        self._passphrase = dialog.texts()[0]
        # (not remembered: neither is the one before)
        self._keep_passphrase = dialog.remember_box.isChecked() if keyring is not None else None
        return True

    def _open_key(self):
        """Whether the key file of the form is there and open."""
        path = self._key_path()
        if not os.path.isfile(path):
            self._on_key_answered(path, "missing", "There is no such file.", False)
            self.key_path_edit.setFocus()
            return False
        try:
            return self._unlock_key(path)
        except Cancelled:
            self.stopped()
            return False

    def _start(self, test, params=None):
        """Connect with ``params`` (the form's if None) in a thread; for a
        ``test``, only say whether it works."""
        if params is None:
            self._parse_target()
            before = self._signed_in()
            if before is None and self._password_wanted and not self._by_key and not self.password_edit.text():
                # (the saved password is on its way: this goes on when it comes)
                self._after_keyring = test
                self.keyring_status.stop()
                self.keyring_status.hide()
                self._begin("Looking in the keyring…")
                return
            if not self._validate(test):
                return
            if paramiko is None:
                self.fail(NO_PARAMIKO)
                return
            if before is not None:  # (its password is in that connection, in memory)
                params = {k: v for k, v in before.connect_params.items() if v and k != "timeout"}
            elif self._auth() != "key" or self._open_key():
                params = self._get_connection_params()
            else:
                return
        try:
            thread = _ConnectThread(params, timeout=10.0 if test else 30.0, test=test)
        except SSHConnectionError as e:
            self.fail(str(e))
            return
        thread.succeeded.connect(self._on_succeeded)
        thread.failed.connect(self._on_failed)
        thread.asked.connect(self._on_asked)
        ConnectionDialog._running.add(thread)
        thread.finished.connect(lambda t=thread: ConnectionDialog._running.discard(t))
        self._attempt = thread
        self._begin(f"Testing {params['host']}…" if test else f"Connecting to {params['host']}…")
        thread.start()

    def _remember_secrets(self, thread):
        """After connecting: have the keyring keep the password or passphrase
        if it is to be remembered. (A password the server did not ask for, as
        it took a key, may be a wrong one.)"""
        params = thread.params
        if (
            params.get("password")
            and self.remember_box.isChecked()
            and not thread.connection.signed_in_by_key
        ):
            _in_background(
                _keyring_set,
                self._password_account(params.get("username"), params["host"], params.get("port")),
                params["password"],
            )
        if params.get("passphrase") and self._keep_passphrase is not None:
            name = f"key:{params['key_path']}"
            if self._keep_passphrase:
                _in_background(_keyring_set, name, params["passphrase"])
            else:
                _in_background(_keyring_delete, name)

    def _mark_profile(self, thread, failed):
        """Note on the profile chosen how an attempt went, if it was at its
        server."""
        if not 0 <= self._selected < len(self._profiles):
            return
        profile = self._profiles[self._selected]
        if not self._is_server(thread.params, profile):
            return
        profile.last_failed = failed
        if not failed and not thread.test:
            profile.last_used = time.time()
        self._save_profiles()
        self._show_servers()

    def _on_succeeded(self, result):
        thread = self.sender()
        if thread is not self._attempt:
            return
        self._attempt = None
        if thread.test:
            self._mark_profile(thread, failed=False)
            self._not_done()
            how = "password" if thread.params.get("password") and not thread.connection.signed_in_by_key else "key"
            self.banner.say(
                f"It works: {thread.params['host']} let you in with your {how}, and answers in {max(1, thread.rtt_ms)} ms.",
                "success",
            )
            return
        self._remember_secrets(thread)
        ConnectionDialog._made.add(result)
        if self.save_box.isChecked():
            self._save_form_profile()
        self._mark_profile(thread, failed=False)
        saved = 0 <= self._selected < len(self._profiles)
        self._save_state(last_profile=self._profiles[self._selected].name if saved else None)
        self._ssh_connection = result
        self._job_over()
        self.foot.over()
        self.connectionEstablished.emit(result)
        self.accept()

    def _on_asked(self, question):
        """The server asks for more than the key or password: a code, say."""
        thread = self.sender()
        if thread is not self._attempt:
            return
        self._asking = ask_for_more(question, self)
        if self._asking.exec_() == QDialog.Accepted:
            question.answers = self._asking.texts()
        elif thread is self._attempt:  # (and the time for it was not up)
            self._stop_attempt()
        self._asking = None
        question.answered.set()

    def _on_failed(self, error):
        thread = self.sender()
        if thread is not self._attempt:
            return
        self._attempt = None
        if self._asking is not None:
            self._asking.reject()
        if isinstance(error, UnknownHostKey):
            self._not_done()  # (the wait is now on the user)
            self.foot.say("Compare the key of the server to go on")
            if self._trust(error):
                try:
                    trust_host_key(error.hostname, error.key)
                except OSError as e:
                    self.fail(f"The key of the server could not be saved. {not_written(KNOWN_HOSTS_FILE, e)}")
                    return
                self._start(thread.test, thread.params)
                return
            self.stopped("Not connected: the key of the server was not accepted")
            return
        self._mark_profile(thread, failed=True)
        self._show_failure(error, thread.params, thread.timeout)

    def _show_failure(self, error, params, timeout):
        """What went wrong, in the banner, with what to do about it."""
        text, way = what_to_do(error, params, timeout)
        link = {
            "again": ("Try again", self.go),
            "key": ("Use a key instead", self._use_key),
            "password": ("Use the password", self._use_password),
            "port": ("Change the port", self._change_port),
            "changed": ("What to do…", lambda: self._show_changed_key(error)),
        }.get(way)
        self.fail(text, link)
        self._refresh()
        if way == "retype":
            self.password_edit.selectAll()
            self.password_edit.setFocus()
        elif isinstance(error, HostKeyChanged):
            self._show_changed_key(error)

    def _show_changed_key(self, error):
        ChangedKeyDialog(error, self).exec_()

    def _change_port(self):
        self.more.put_open(True)
        self.port_edit.setFocus()
        self.port_edit.selectAll()

    def _trust(self, error):
        """Whether the user trusts the key of a server not known yet, shown
        to compare before anything is sent to it."""
        asked_for = self.host_edit.text().strip() if error.gateway else ""
        return TrustDialog(error, asked_for, self).exec_() == QDialog.Accepted

    def _stop_attempt(self):
        """Stop, in the foot while it connects or tests."""
        if self._attempt is not None:
            self._abandon()
            self.stopped()
        elif self._after_keyring is not None:
            self._after_keyring = None  # (the password is still filled in)
            self.stopped()
            self._show_keyring_wait()

    def _abandon(self):
        """Drop the connection being made; its thread ends by itself."""
        thread, self._attempt = self._attempt, None
        if thread is None:
            return
        for signal in (thread.succeeded, thread.failed, thread.asked):
            try:
                signal.disconnect()
            except TypeError:
                pass
        thread.cancel()

    def reject(self):
        """Close (Cancel, Escape, the title bar's close), dropping a
        connection being made."""
        self._abandon()
        self._after_keyring = None
        self._busy_timer.stop()
        super().reject()

    def get_connection(self) -> Optional[SSHConnection]:
        """Get the established connection (after the window was accepted)."""
        return self._ssh_connection


def _column(*widgets):
    """The ``widgets`` one under the other, as wide as they are."""
    both = QWidget()
    column = QVBoxLayout(both)
    column.setContentsMargins(0, 0, 0, 0)
    column.setSpacing(SPACE_XS)
    for widget in widgets:
        button = isinstance(widget, QAbstractButton)  # (else a click beside it would press it)
        column.addWidget(widget, 0, Qt.AlignLeft if button else Qt.Alignment())
    return both


def _beside(*widgets, stretch=0):
    """The ``widgets`` in a line, the first taking the room that is left (or
    ``stretch`` after them all)."""
    line = QWidget()
    row = QHBoxLayout(line)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(SPACE_S)
    for i, widget in enumerate(widgets):
        row.addWidget(widget, 1 if i == 0 and not stretch else 0)
    if stretch:
        row.addStretch(stretch)
    return line
