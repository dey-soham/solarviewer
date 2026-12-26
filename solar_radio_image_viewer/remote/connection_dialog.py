"""
SSH Connection Dialog for SolarViewer.

Saved servers in a sidebar, one form (server, how to sign in, the profile's
name), and a footer that shows every action and its result: Test, Cancel and
Connect. Connecting and testing run in a thread (they can take the whole
timeout), the footer showing it with Cancel to abort.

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

from PyQt5.QtCore import Qt, QThread, QTimer, pyqtSignal
from PyQt5.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ..ui.activity import ActivityLabel, Spinner
from ..ui.background import Cancelled, run_in_thread
from ..ui.errors import ask, show_warning
from ..ui.geometry import fit_to_screen
from ..ui.styles import RADIUS, SPACE_L, SPACE_M, SPACE_S, SPACE_XS, set_tone, themed
from ..ui.widgets import PathEdit, empty_note, foot_buttons, kicker, rule, segmented
from .browser_parts import ElidedLabel, PlaceRow, SmallLink, WrappedLabel, waited
from .connection_parts import (
    AskDialog,
    ImportDialog,
    Mark,
    ServerList,
    ServerRow,
    SnugDialog,
    TrustDialog,
    account,
    try_key,
)
from .ssh_config import hops, host_names, look_up, read_config
from .ssh_manager import (
    ConnectionProfile,
    HostKeyChanged,
    LoginRefused,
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
NO_KEYRING = "Install the keyring package to have it remembered"
FORM_LABEL_WIDTH = 76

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


def _short_reason(error, params, timeout):
    """Why a connection failed, in a few words for the footer (an error of a
    gateway names it, and is said as it is, as is what only the user can put
    right)."""
    text = str(error).strip() or type(error).__name__
    lowered = text.lower()
    user = params.get("username") or getpass.getuser()
    if isinstance(error, HostKeyChanged):
        return "Server key has changed"
    if lowered.startswith("the gateway") or getattr(error, "gateway", "") or (
        isinstance(error, LoginRefused) and not lowered.startswith("authentication failed")
    ):
        return text if ". " in text else text.rstrip(".")
    if "timed out" in lowered or "timeout" in lowered:
        return f"Timed out after {timeout:.0f} s"
    if any(w in lowered for w in ("name or service", "nodename", "getaddrinfo", "resolve", "not known")):
        return "Host not found"
    if "refused" in lowered or "unable to connect" in lowered:
        return "Connection refused"
    if "protocol banner" in lowered:
        return "What answers there is not an SSH server"
    ways = re.search(r"allowed types: (.*)", lowered)
    if ways:  # (some of the ways to sign in are not open there at all)
        by_password = "password" in ways[1] or "keyboard-interactive" in ways[1]
        if params.get("password") and not by_password:
            return "The server takes no password: sign in with a key"
        if not params.get("password") and "publickey" not in ways[1]:
            return "The server takes no key: sign in with a password"
    if "auth" in lowered:
        if params.get("password"):
            return f"Password rejected for {user}"
        if params.get("key_path"):
            return f"Key rejected for {user}"
        return f"No key accepted for {user}"
    first = text.splitlines()[0]
    first = re.sub(r"^(SSH error|Connection failed):\s*(\[Errno [^\]]*\]\s*)?", "", first)
    return first if len(first) <= 160 else first[:157] + "…"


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


class ConnectionDialog(SnugDialog):
    """
    Dialog for configuring SSH connections.

    Signals:
        connectionEstablished(SSHConnection): Emitted when connection succeeds
    """

    connectionEstablished = pyqtSignal(object)  # SSHConnection
    _agent_answered = pyqtSignal(object)  # what it holds (None: no agent)
    _keyring_answered = pyqtSignal(str, object)  # account, password or None
    _key_answered = pyqtSignal(str, str, str, bool)  # key file, try_key's answer, remembered
    _config_answered = pyqtSignal(object, object)  # what was asked, a Target

    PROFILES_FILE = Path.home() / ".config" / "solarviewer" / "ssh_profiles.json"
    STATE_FILE = Path.home() / ".config" / "solarviewer" / "ssh_dialog.json"

    AUTH_METHODS = (
        ("agent", "SSH agent", "With the keys the SSH agent holds, or the ones in ~/.ssh"),
        ("key", "Key file", "With one private key file"),
        ("password", "Password", "With the password of your account on the server"),
    )

    # Connections being made, kept until their threads end (closing the
    # dialog does not wait for them)
    _running: set = set()
    # The connections made in this session: the dot of a server that one of
    # them is still on is green
    _made = weakref.WeakSet()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Connect to remote server")
        self.setModal(True)

        self._ssh_connection: Optional[SSHConnection] = None
        self._attempt: Optional[_ConnectThread] = None  # connecting now
        self._asking: Optional[AskDialog] = None  # with what the server asks
        self._profiles: List[ConnectionProfile] = []
        self._selected = -1  # the profile's index in _profiles, -1: a new connection
        self._loading = False  # the form being filled: its changes are not edits
        self._host_typed = False  # Host was typed in since the form was filled
        # The passphrase of a key file, asked for on connect (this session),
        # and whether to remember it (None: the keyring has it)
        self._passphrase, self._passphrase_of, self._keep_passphrase = "", "", None
        self._agent_lines = None  # what the agent holds (None: no agent)
        self._agent_known = False  # whether the agent was asked yet
        self._auth_chosen = False  # how to sign in decided (not just the default)
        self._password_wanted = ""  # the keyring account being looked up
        # The account whose password came from the keyring, and whether it is
        # still the one in the field
        self._password_kept, self._password_filled = "", False
        self._after_keyring = None  # test or not, of the start that waits for it
        self._config_wanted = None  # what ~/.ssh/config is being asked about
        self._config_keys = []  # the key files it names for the form's server
        self._rows = []
        self._focus_before = None  # what had the keyboard before connecting
        self._load_profiles()

        self._build()
        themed(self, self._apply_style)
        self._rebuild_sidebar()
        self._agent_answered.connect(self._on_agent_answered)
        self._keyring_answered.connect(self._on_keyring_answered)
        self._key_answered.connect(self._on_key_answered)
        self._config_answered.connect(self._on_config_answered)
        self._select_initial()
        # The sidebar keeps its width: the form keeps room for a host name
        self.setMinimumWidth(self.sidebar.minimumWidth() + 440)
        fit_to_screen(self, 760, self.sizeHint().height())
        _in_background(self._ask_agent)

        try:
            from ..ui.styles import set_hand_cursor
            set_hand_cursor(self)
        except ImportError:
            pass

    # ------------------------------------------------------------------ UI

    def _build(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        body = QHBoxLayout()
        body.setSpacing(0)
        body.addWidget(self._build_sidebar())
        self.form = self._build_form()
        body.addWidget(self.form, 1)
        root.addLayout(body, 1)
        root.addWidget(self._build_footer())

    def _build_sidebar(self):
        self.sidebar = QFrame()
        self.sidebar.setObjectName("Sidebar")
        self.sidebar.setFixedWidth(208)
        layout = QVBoxLayout(self.sidebar)
        layout.setContentsMargins(10, SPACE_L, 10, 14)
        layout.setSpacing(6)

        heading = kicker("Saved servers")
        heading.setContentsMargins(6, 0, 0, 0)
        layout.addWidget(heading)

        self.rows_host = ServerList()
        self.rows_host.keyPressed.connect(self._on_list_key)
        self.rows_host.menuRequested.connect(self._open_menu)
        self.rows_host.focusChanged.connect(self._show_selected)
        self.rows_layout = QVBoxLayout(self.rows_host)
        self.rows_layout.setContentsMargins(0, 0, 0, 0)
        self.rows_layout.setSpacing(1)
        self.rows_scroll = QScrollArea()
        self.rows_scroll.setObjectName("ConnRows")
        self.rows_scroll.setWidgetResizable(True)
        self.rows_scroll.setFrameShape(QFrame.NoFrame)
        self.rows_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.rows_scroll.setFocusPolicy(Qt.NoFocus)
        self.rows_scroll.setWidget(self.rows_host)
        layout.addWidget(self.rows_scroll, 1)

        layout.addWidget(rule())
        self.new_btn = PlaceRow("plus", "New connection", "Connect to a server that is not in the list")
        self.new_btn.setFocusPolicy(Qt.TabFocus)
        self.new_btn.clicked.connect(lambda: self._select(-1))
        layout.addWidget(self.new_btn)

        line = QHBoxLayout()
        line.setContentsMargins(6, 4, 0, 0)
        note = QLabel("Hosts in ~/.ssh/config")
        note.setObjectName("Meta")
        line.addWidget(note)
        line.addStretch()
        self.import_link = SmallLink("Import…", self._import_ssh_config)
        self.import_link.setToolTip("Choose hosts of ~/.ssh/config to add to the saved servers")
        line.addWidget(self.import_link)
        layout.addLayout(line)
        return self.sidebar

    def _field(self, placeholder="", kind=QLineEdit, tip=""):
        edit = kind()
        edit.setPlaceholderText(placeholder)
        edit.setToolTip(tip)
        return edit

    def _label(self, text, width=FORM_LABEL_WIDTH, buddy=None):
        label = QLabel(text)
        label.setObjectName("Hint")
        if width:
            label.setFixedWidth(width)
        label.setBuddy(buddy)
        return label

    def _error_label(self):
        label = WrappedLabel()
        set_tone(label, "error")  # (a role's colour would win over the tone)
        label.hide()
        return label

    def _hint(self, text=""):
        return WrappedLabel(text, "Meta")

    def _build_form(self):
        form = QFrame()
        layout = QVBoxLayout(form)
        layout.setContentsMargins(SPACE_L, SPACE_L, SPACE_L, SPACE_L)
        layout.setSpacing(SPACE_M)

        # --- Server
        server = QVBoxLayout()
        server.setSpacing(8)
        server.addWidget(kicker("Server"))
        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(8)
        self.host_edit = self._field(
            "hostname or user@hostname",
            tip="The server's name or address, or the name it has in ~/.ssh/config",
        )
        self.port_edit = self._field("22", tip="Empty: the port in ~/.ssh/config, or 22")
        self.port_edit.setFixedWidth(72)
        self.username_edit = self._field(
            getpass.getuser(),
            tip=f"Your name on the server. Empty: the user in ~/.ssh/config, or {getpass.getuser()}",
        )
        grid.addWidget(self._label("Host", buddy=self.host_edit), 0, 0)
        grid.addWidget(self.host_edit, 0, 1)
        grid.addWidget(self._label("Port", None, self.port_edit), 0, 2)
        grid.addWidget(self.port_edit, 0, 3)
        grid.addWidget(self._label("Username", buddy=self.username_edit), 1, 0)
        grid.addWidget(self.username_edit, 1, 1, 1, 3)
        grid.setColumnStretch(1, 1)
        server.addLayout(grid)
        self.host_error = self._error_label()
        server.addWidget(self.host_error)
        # Where the three lead, with what ~/.ssh/config adds
        self.target_note = self._hint()
        server.addWidget(self.target_note)
        self._config_timer = QTimer(self)
        self._config_timer.setSingleShot(True)
        self._config_timer.setInterval(250)
        self._config_timer.timeout.connect(self._look_in_config)
        layout.addLayout(server)

        # --- Sign in with
        auth = QVBoxLayout()
        auth.setSpacing(8)
        auth.addWidget(kicker("Sign in with"))
        self.auth_group = QButtonGroup(self)
        self.auth_group.setExclusive(True)
        self.auth_buttons = {}
        buttons = []
        for key, text, tip in self.AUTH_METHODS:
            button = QPushButton(text)
            button.setCheckable(True)
            button.setAutoDefault(False)
            button.setToolTip(tip)
            self.auth_group.addButton(button)
            self.auth_buttons[key] = button
            buttons.append(button)
        track = segmented(buttons, role="HeaderSegmented")
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(track)
        row.addStretch()
        auth.addLayout(row)
        self.auth_group.buttonClicked.connect(lambda _b: self._on_auth_changed())

        self.auth_stack = QStackedWidget()
        for page in (self._agent_page(), self._key_page(), self._password_page()):
            self.auth_stack.addWidget(page)
        auth.addWidget(self.auth_stack)
        layout.addLayout(auth, 1)

        # --- Profile
        layout.addWidget(rule())
        profile = QVBoxLayout()
        profile.setSpacing(8)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.name_edit = self._field(
            "Name of the saved server", tip="What the server is called under Saved servers"
        )
        row.addWidget(self._label("Name", buddy=self.name_edit))
        row.addWidget(self.name_edit, 1)
        self.save_switch = QCheckBox("Save to list")
        self.save_switch.setObjectName("Switch")
        self.save_switch.setChecked(True)
        self.save_switch.setToolTip("Keep the server under Saved servers once it is connected")
        row.addWidget(self.save_switch)
        profile.addLayout(row)
        self.name_error = self._error_label()
        profile.addWidget(self.name_error)
        self.change_note = QWidget()
        row = QHBoxLayout(self.change_note)
        row.setContentsMargins(0, 0, 0, 0)
        self.change_label = self._hint()
        row.addWidget(self.change_label, 1)
        self.keep_link = SmallLink("Keep both", self._keep_both)
        self.keep_link.setToolTip("Save this server as another one, and leave that one as it is")
        row.addWidget(self.keep_link)
        self.change_note.hide()
        profile.addWidget(self.change_note)
        layout.addLayout(profile)

        # Edits: parse a pasted target, follow the host, clear a test result
        self.host_edit.textEdited.connect(self._on_host_edited)
        self.host_edit.editingFinished.connect(self._parse_target)
        self.key_path_edit.textChanged.connect(lambda _t: self._key_timer.start())
        self.password_edit.textEdited.connect(self._on_password_typed)
        for edit in (
            self.host_edit, self.port_edit, self.username_edit,
            self.key_path_edit, self.password_edit, self.name_edit,
        ):
            edit.textChanged.connect(self._on_edited)
        for edit in (self.host_edit, self.port_edit, self.username_edit):
            edit.textChanged.connect(self._on_server_changed)
        self.remember_switch.toggled.connect(self._on_remember_toggled)
        self.save_switch.toggled.connect(self._on_edited)
        self.port_edit.editingFinished.connect(self._validate_port)
        return form

    def _page(self):
        page = QWidget()
        box = QVBoxLayout(page)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(8)
        return page, box

    def _agent_page(self):
        page, box = self._page()
        self.agent_status = ActivityLabel()
        self.agent_status.label.setObjectName("Meta")
        self.agent_status.label.setWordWrap(True)
        box.addWidget(self.agent_status)
        self.agent_box = QFrame()
        self.agent_box.setObjectName("Field")
        self.agent_layout = QVBoxLayout(self.agent_box)
        self.agent_layout.setContentsMargins(SPACE_S, SPACE_XS, SPACE_S, SPACE_XS)
        self.agent_layout.setSpacing(2)
        box.addWidget(self.agent_box)
        self.agent_note = self._hint()
        box.addWidget(self.agent_note)
        box.addStretch()
        return page

    def _key_page(self):
        page, box = self._page()
        row = QHBoxLayout()
        row.setSpacing(8)
        self.key_path_edit = self._field(
            "Private key file", kind=PathEdit,
            tip="The private key: the file without “.pub”. It stays on this computer",
        )
        self.browse_key_btn = QPushButton("Browse…")
        self.browse_key_btn.setAutoDefault(False)
        self.browse_key_btn.setToolTip("Choose the key file")
        self.browse_key_btn.clicked.connect(self._browse_key_file)
        row.addWidget(self.key_path_edit, 1)
        row.addWidget(self.browse_key_btn)
        box.addLayout(row)
        self.key_error = self._error_label()
        box.addWidget(self.key_error)
        row = QHBoxLayout()
        self.key_note = self._hint()
        row.addWidget(self.key_note, 1)
        self.forget_link = SmallLink("Forget", self._forget_passphrase)
        self.forget_link.setToolTip("Remove the passphrase from the system keyring")
        self.forget_link.hide()
        row.addWidget(self.forget_link)
        box.addLayout(row)
        box.addStretch()
        self._key_timer = QTimer(self)  # (a path being typed is looked at when it rests)
        self._key_timer.setSingleShot(True)
        self._key_timer.setInterval(250)
        self._key_timer.timeout.connect(self._look_at_key)
        return page

    def _password_page(self):
        page, box = self._page()
        self.password_edit = self._field(
            "Password", tip="Sent to the server only, once its key is known to be the right one"
        )
        self.password_edit.setEchoMode(QLineEdit.Password)
        self.password_edit.setAccessibleName("Password")
        box.addWidget(self.password_edit)
        self.password_error = self._error_label()
        box.addWidget(self.password_error)
        self.keyring_status = ActivityLabel()
        self.keyring_status.label.setObjectName("Meta")
        self.keyring_status.hide()
        box.addWidget(self.keyring_status)
        self.remember_switch = QCheckBox("Remember in system keyring")
        self.remember_switch.setObjectName("Switch")
        self.remember_switch.setEnabled(keyring is not None)
        self.remember_switch.setToolTip(
            "Keep the password in this computer's keyring once it has connected. Off: it is removed there"
            if keyring is not None
            else NO_KEYRING
        )
        box.addWidget(self.remember_switch)
        box.addStretch()
        return page

    def _build_footer(self):
        footer = QFrame()
        footer.setObjectName("CanvasBar")
        layout = QHBoxLayout(footer)
        layout.setContentsMargins(16, 10, 16, 10)
        layout.setSpacing(8)

        self.test_btn = QPushButton("Test connection")
        self.test_btn.setAutoDefault(False)
        self.test_btn.setToolTip("Sign in and out again, to see whether the server lets you in")
        self.test_btn.clicked.connect(self._test_connection)
        layout.addWidget(self.test_btn)

        self.result_mark = Mark()
        self.result_mark.hide()
        layout.addWidget(self.result_mark)
        self.result_spinner = Spinner(12)
        layout.addWidget(self.result_spinner)
        self._busy_text = ""
        self._busy_since = 0.0
        self._busy_timer = QTimer(self)  # how long connecting has taken
        self._busy_timer.setInterval(1000)
        self._busy_timer.timeout.connect(self._update_busy_text)
        self.result_label = WrappedLabel()
        layout.addWidget(self.result_label, 1)

        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.setAutoDefault(False)
        self.cancel_btn.clicked.connect(self._cancel)
        layout.addWidget(self.cancel_btn)
        self.connect_btn = QPushButton("Connect")
        self.connect_btn.setObjectName("PrimaryButton")
        self.connect_btn.setDefault(True)
        self.connect_btn.setToolTip("Sign in and keep the connection, to open files on the server (Enter)")
        self.connect_btn.clicked.connect(self._connect)
        layout.addWidget(self.connect_btn)
        foot_buttons(self.test_btn, self.cancel_btn, self.connect_btn)
        return footer

    def _apply_style(self, p):
        """What the shared roles lack: a saved server is a QFrame of labels,
        so it takes PlaceRow's look here."""
        self.setStyleSheet(f"""
            QScrollArea#ConnRows, QScrollArea#ConnRows > QWidget > QWidget {{
                background: transparent;
            }}
            QFrame#ProfileRow {{
                background: transparent;
                border: 1px solid transparent;
                border-left: 2px solid transparent;
                border-radius: {RADIUS}px;
            }}
            QFrame#ProfileRow:hover {{
                background-color: {p['hover']};
            }}
            QFrame#ProfileRow[selected="true"] {{
                background-color: {p['window']};
                border-left-color: {p['highlight']};
            }}
            QFrame#ProfileRow[focused="true"] {{
                border: 1px solid {p['highlight']};
                border-left-width: 2px;
            }}
        """)

    def showEvent(self, event):
        super().showEvent(event)
        if not event.spontaneous():  # (not back from the taskbar)
            self._show_selected()
            self._put_focus()

    def _put_focus(self):
        """The keyboard where something is still to be typed, else on Connect."""
        if not self.host_edit.text():
            self.host_edit.setFocus()
        elif self._auth() == "password" and not self.password_edit.text():
            self.password_edit.setFocus()
        else:
            self.connect_btn.setFocus()

    # ------------------------------------------------------------ sidebar

    def _profile_state(self, profile):
        """"connected" while a connection of this session to that server and
        user is open, "failed" if the last attempt was, else "idle"."""
        for connection in ConnectionDialog._made:
            if connection.is_connected() and self._is_server(connection.connect_params, profile):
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

    def _rebuild_sidebar(self):
        while self.rows_layout.count():
            item = self.rows_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)  # (gone at once; deleteLater waits)
                widget.deleteLater()
        self._rows = []
        for i, profile in enumerate(self._profiles):
            row = ServerRow(i, profile, self._profile_state(profile))
            row.clicked.connect(self._on_row_clicked)
            row.doubleClicked.connect(self._double_clicked)
            row.renameRequested.connect(self._rename_profile)
            row.duplicateRequested.connect(self._duplicate_profile)
            row.deleteRequested.connect(self._delete_profile)
            row.copyRequested.connect(self._copy_ssh_command)
            self.rows_layout.addWidget(row)
            self._rows.append(row)
        if not self._profiles:  # (in the middle of the column, not a line at its top)
            self.rows_layout.addStretch()
            self.rows_layout.addWidget(empty_note("Servers you save show here."))
        self.rows_layout.addStretch()
        self.rows_host.setFocusPolicy(Qt.StrongFocus if self._profiles else Qt.NoFocus)
        self._show_selected()

    def _show_selected(self):
        """Mark the server in the form, and have it in view."""
        for row in self._rows:
            row.set_selected(row.index == self._selected, self.rows_host.hasFocus())
        self.new_btn.setProperty("current", "true" if self._selected < 0 else "false")
        self.new_btn.style().unpolish(self.new_btn)
        self.new_btn.style().polish(self.new_btn)
        if 0 <= self._selected < len(self._rows):
            self.rows_layout.activate()
            self.rows_scroll.ensureWidgetVisible(self._rows[self._selected], 0, 0)

    def _on_row_clicked(self, index):
        self.rows_host.setFocus()
        self._select(index)

    def _on_list_key(self, key):
        last = len(self._profiles) - 1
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
            self._rows[self._selected].open_menu()

    def _select_initial(self):
        last = self._load_state().get("last_profile")
        index = next((i for i, p in enumerate(self._profiles) if p.name == last), -1)
        self._select(index)

    def _select(self, index):
        """Load profile ``index`` (-1: a new connection) into the form."""
        if self._attempt is not None:
            return
        self._selected = index
        self._auth_chosen = False
        self._end_keyring_wait()
        self._loading = True
        self._clear_errors()
        try:
            self._fill(self._profiles[index] if index >= 0 else None)
        finally:
            self._loading = False
        self._set_result("idle")
        self._show_selected()
        self._update_change_note()
        self._on_server_changed()
        self._look_in_config()  # (at once: nothing is being typed)
        self._update_auth_page()

    def _double_clicked(self, index):
        self._select(index)
        self._connect()

    def _fill(self, profile):
        """The form of ``profile``, or an empty one without."""
        new = profile is None
        if new:
            profile = ConnectionProfile(name="", host="", auth_type=self._default_auth())
        self.host_edit.setText(profile.host)
        self.port_edit.setText(str(profile.port) if profile.port else "")
        self.username_edit.setText(profile.username)
        self.key_path_edit.setText(profile.key_path or _default_key_path())
        self._host_typed = False
        self.password_edit.clear()
        self._password_kept, self._password_filled = "", False
        self.remember_switch.setChecked(False)
        self.name_edit.setText(profile.name)
        self.name_edit.setEnabled(True)
        for edit in (self.host_edit, self.username_edit, self.name_edit):
            edit.setCursorPosition(0)  # (a long one from its start)
        self.save_switch.setChecked(True)
        auth = profile.auth_type if profile.auth_type in self.auth_buttons else "key"
        self._set_auth(auth)
        if not new and auth == "password" and keyring is not None:
            self._password_wanted = self._password_account(profile.username, profile.host, profile.port)
            self._show_keyring_wait()
            _in_background(self._ask_keyring, self._password_wanted)

    def _ask_keyring(self, account):
        """(In a thread.)"""
        saved = _keyring_get(account)
        self._tell("_keyring_answered", account, saved)

    def _tell(self, signal, *args):
        """Emit the ``signal`` of that name, from a thread that may have
        outlived the dialog."""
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
                self.remember_switch.setChecked(True)
            finally:
                self._loading = False
        if test is not None:
            self._set_result("idle")
            self._start(test)
        elif not saved and self.connect_btn.hasFocus():
            self._put_focus()
        elif self.password_edit.hasFocus():
            self.password_edit.selectAll()  # (to be typed over)

    # -------------------------------------------------------------- auth

    def _ask_agent(self):
        """(In a thread.)"""
        self._tell("_agent_answered", _agent_keys())

    def _on_agent_answered(self, lines):
        self._agent_lines = lines
        self._agent_known = True
        if self._selected < 0 and not self._auth_chosen and self._attempt is None:
            self._set_auth(self._default_auth())
        else:
            self._update_auth_page()

    def _default_auth(self):
        """How a new connection signs in: the agent if it has keys."""
        return "agent" if self._agent_lines or not self._agent_known else "key"

    def _auth(self):
        for key, button in self.auth_buttons.items():
            if button.isChecked():
                return key
        return "agent"

    def _set_auth(self, key):
        self.auth_buttons[key].setChecked(True)
        self._update_auth_page()

    def _on_auth_changed(self):
        self._auth_chosen = True
        self._update_auth_page()
        self._on_edited()
        if self._auth() == "password" and not self.password_edit.text():
            self.password_edit.setFocus()  # (to be typed at once)

    def _update_auth_page(self):
        auth = self._auth()
        self.auth_stack.setCurrentIndex(list(self.auth_buttons).index(auth))
        if auth == "agent":
            self._show_agent()
        elif auth == "key":
            self._look_at_key()

    def _show_agent(self):
        lines = self._agent_lines
        self.agent_box.setVisible(bool(lines))
        if not self._agent_known:
            self.agent_status.start("Checking the SSH agent…")
        elif lines is None:
            self.agent_status.stop("No agent found")
        else:
            n = len(lines)
            self.agent_status.stop(f"Agent running · {n} key{'s' if n != 1 else ''} loaded")
            while self.agent_layout.count():
                self.agent_layout.takeAt(0).widget().deleteLater()
            for line in lines[:4] + ([f"+ {n - 4} more"] if n > 4 else []):
                label = ElidedLabel(line)
                label.setToolTip(line if line in lines else "\n".join(lines[4:]))
                self.agent_layout.addWidget(label)
        named = ", ".join(os.path.basename(key) for key in self._config_keys)
        if named:
            note = f"The key ~/.ssh/config names for this host is tried too: {named}."
        elif lines or not self._agent_known:
            note = ""
        else:
            note = (
                "Keys in ~/.ssh that have no passphrase are tried. For another one, choose Key file, "
                "or add it to the agent with ssh-add."
            )
        self.agent_note.setText(note)
        self.agent_note.setVisible(bool(note))

    def _key_path(self):
        return os.path.expanduser(self.key_path_edit.text().strip())

    def _look_at_key(self):
        """Find out, in a thread, whether the key file is locked and its
        passphrase remembered, to say under it what connecting will take."""
        self._key_timer.stop()
        self.key_note.setText("")
        self.forget_link.hide()
        path = self._key_path()
        if path and self._auth() == "key" and paramiko is not None:
            _in_background(self._ask_key, path)

    def _ask_key(self, path):
        """(In a thread.)"""
        if os.path.isfile(path):
            state, why = try_key(path)
            kept = state == "locked" and bool(_keyring_get(f"key:{path}"))
            self._tell("_key_answered", path, state, why, kept)

    def _on_key_answered(self, path, state, why, kept):
        if path != self._key_path():
            return
        if state == "unusable":
            self._show_error(self.key_error, why)
        elif state == "locked":
            self.key_note.setText(
                "Its passphrase is remembered in the system keyring."
                if kept
                else "Its passphrase is asked for when you connect."
            )
            self.forget_link.setVisible(kept)

    def _forget_passphrase(self):
        path = self._key_path()
        _in_background(_keyring_delete, f"key:{path}")
        self._passphrase = ""
        self._on_key_answered(path, "locked", "", False)

    def _browse_key_file(self):
        path = self._key_path()
        start = path if os.path.exists(path) else str(Path.home() / ".ssh")
        path, _ = QFileDialog.getOpenFileName(
            self, "Choose the private key", start, "All files (*)"
        )
        if path:
            self.key_path_edit.setText(path)

    # -------------------------------------------------------- form events

    def _on_host_edited(self, text):
        """A paste (many characters at once) of user@host:port is split."""
        self._host_typed = True
        previous = getattr(self, "_last_host_text", "")
        self._last_host_text = text
        if abs(len(text) - len(previous)) > 1 and ("@" in text or ":" in text):
            self._parse_target()

    def _parse_target(self):
        """Split user@host:port in Host into the three fields. (Of a saved
        server that has a user in its host as well, the Username counts.)"""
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
        """Any change after a test clears its result."""
        if self._loading:
            return
        if self._attempt is None:
            self._set_result("idle")
        self._clear_errors()
        self.name_edit.setEnabled(self.save_switch.isChecked())
        self._update_change_note()

    def _on_server_changed(self, *_):
        """Another host, port or user: the password the keyring gave for the
        last one is not for it, and ~/.ssh/config may know it."""
        if self._loading:
            return
        if self._password_filled:
            self._loading = True
            try:
                self.password_edit.clear()
                self.remember_switch.setChecked(False)
            finally:
                self._loading = False
            self._password_filled, self._password_kept = False, ""
        self.name_edit.setPlaceholderText(
            self._saved_as()[0] if self.host_edit.text().strip() else "Name of the saved server"
        )
        if self.host_edit.text().strip():
            self._config_timer.start()
        else:
            self._look_in_config()

    def _on_password_typed(self, _text):
        self._password_filled = False  # (the keyring's until now)

    def _on_remember_toggled(self, on):
        """Turned off, it is forgotten at once, whatever is connected to next."""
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
            self._show_target("Paste user@host:port into Host to fill in all three.")
            return
        self._config_wanted = (
            host.rsplit("@", 1)[-1], self._port_value(), self.username_edit.text().strip()
        )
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
        text = "Connects to " + account(target.hostname, target.port, target.user or getpass.getuser())
        if target.jump:
            try:
                text += " through " + ", ".join(name for name, _port, _user in hops(target.jump))
            except ValueError:
                pass
        elif target.command:
            text += " by its ProxyCommand"
        self._show_target(text + (" (from ~/.ssh/config)" if from_config else ""), target)

    def _show_target(self, text, target=None):
        self.target_note.setText(text)
        self.port_edit.setPlaceholderText(str(target.port) if target else "22")
        self.username_edit.setPlaceholderText((target and target.user) or getpass.getuser())
        self._config_keys = target.keys if target else []
        if self._auth() == "agent":
            self._show_agent()

    def _show_error(self, label, text):
        label.setText(text)
        label.show()

    def _clear_errors(self):
        for label in (self.host_error, self.key_error, self.password_error, self.name_error):
            label.hide()

    def _validate_port(self):
        if self.port_edit.text().strip() and self._port_value() is None:
            self._show_error(self.host_error, "Port must be a number from 1 to 65535.")
            return False
        return True

    def _validate(self, test=False):
        """Show what is wrong under its field; whether the form is fine."""
        self._clear_errors()
        wrong = []
        if not self.host_edit.text().strip():
            self._show_error(self.host_error, "Enter a host.")
            wrong.append(self.host_edit)
        elif not self._validate_port():
            wrong.append(self.port_edit)
        auth = self._auth()
        if auth == "key":
            path = self._key_path()
            if not path:
                self._show_error(self.key_error, "Choose a key file.")
                wrong.append(self.key_path_edit)
            elif not os.path.isfile(path):
                self._show_error(self.key_error, "No such key file.")
                wrong.append(self.key_path_edit)
        elif auth == "password" and not self.password_edit.text():
            self._show_error(self.password_error, "Enter the password.")
            wrong.append(self.password_edit)
        if not test and self.save_switch.isChecked() and self.host_edit.text().strip():
            name, index = self._saved_as()
            if any(p.name == name for i, p in enumerate(self._profiles) if i != index):
                self._show_error(self.name_error, "Another saved server has this name.")
                wrong.append(self.name_edit)
        if wrong:
            wrong[0].setFocus()
        return not wrong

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
            and self.save_switch.isChecked()
            and not self._is_server(self._form_server(), self._profiles[self._selected])
        )
        if changed:
            old = self._profiles[self._selected]
            self.change_label.setText(
                f"Connecting replaces {account(old.host, old.port, old.username)} in the saved "
                f"server “{old.name}”."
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
                return "Enter a name."
            return "Another saved server has this name." if name in others else ""

        dialog = AskDialog("Rename saved server", "", "Rename", [("Name", profile.name, False)], check, parent=self)
        if dialog.exec_() != QDialog.Accepted:
            return
        name = dialog.texts()[0].strip()
        if self._load_state().get("last_profile") == profile.name:
            self._save_state(last_profile=name)
        if index == self._selected:
            self._loading = True
            self.name_edit.setText(name)
            self._loading = False
        profile.name = name
        self._save_profiles()
        self._rebuild_sidebar()

    def _duplicate_profile(self, index):
        copy = dataclasses.replace(self._profiles[index], last_used=0.0, last_failed=False)
        copy.name = self._free_name(f"{copy.name} copy")
        self._profiles.insert(index + 1, copy)
        self._save_profiles()
        self._selected = -1  # (the rows are made anew)
        self._rebuild_sidebar()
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
            "It is removed from the saved servers"
            + (f", and its {what} from the system keyring if it is remembered there." if secret else "."),
            "Delete",
        ):
            return
        if secret:
            _in_background(_keyring_delete, secret)
        del self._profiles[index]
        self._save_profiles()
        chosen = self._selected
        self._selected = -1 if index == chosen else chosen - (index < chosen)
        self._rebuild_sidebar()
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
        self._set_result("idle", f"Copied: {command}")

    def _import_ssh_config(self):
        """Add hosts of ~/.ssh/config, by their names there: what the file
        says of them it goes on saying."""
        try:
            hosts = run_in_thread(self, "Reading ~/.ssh/config…", self._config_hosts)
        except Cancelled:
            return
        except Exception as e:
            self._set_result("failed", "~/.ssh/config could not be read", str(e))
            return
        known = {p.name for p in self._profiles} | {p.host for p in self._profiles}
        new = [target for target in hosts if target.name not in known]
        if not new:
            self._set_result("idle", "No new hosts in ~/.ssh/config" if hosts else "No hosts in ~/.ssh/config")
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
        self._rebuild_sidebar()

    @staticmethod
    def _config_hosts():
        """(In a thread.) The hosts ~/.ssh/config names, as Targets."""
        text = read_config()
        return [look_up(text, name) for name in host_names(text)] if text else []

    # ----------------------------------------------------------- results

    def _set_result(self, state, message="", detail=""):
        """The footer's line: idle, testing, connecting, ok or failed."""
        busy = state in ("testing", "connecting")
        if busy and self.form.isEnabled():
            self._focus_before = self.focusWidget()
        self.test_btn.setVisible(not busy)
        self.connect_btn.setEnabled(not busy)
        self.cancel_btn.setToolTip("Stop, and stay in this window" if busy else "Close this window (Esc)")
        self.sidebar.setEnabled(not busy)
        self.form.setEnabled(not busy)
        self.result_spinner.setVisible(busy)
        if busy:
            self._busy_text, self._busy_since = message, time.monotonic()
            self._busy_timer.start()
        else:
            self._busy_timer.stop()
            if self._focus_before is not None:  # (disabled, it lost the keyboard)
                self._focus_before.setFocus()
                self._focus_before = None
        if state == "idle" or busy:
            self.result_mark.hide()
        elif state == "ok":
            self.result_mark.set_state("status_on", check=True)
            self.result_mark.show()
        else:
            self.result_mark.set_state("status_off")
            self.result_mark.show()
        self.result_label.setText(message)
        self.result_label.setToolTip(detail if detail != message else "")
        set_tone(self.result_label, "error" if state == "failed" else None)

    def _update_busy_text(self):
        self.result_label.setText(waited(self._busy_text, self._busy_since))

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
            self.host_edit.setText(params.get("host") or "")
            self.port_edit.setText(str(int(params["port"])) if params.get("port") else "")
            self.username_edit.setText(params.get("username") or "")
            self.key_path_edit.setText(params.get("key_path") or _default_key_path())
            # (a password is typed again: this one may be what was refused)
            self._set_auth(
                "password" if params.get("password") else "key" if params.get("key_path") else "agent"
            )
            self.save_switch.setChecked(False)
        finally:
            self._loading = False
        self.name_edit.setEnabled(False)
        self._auth_chosen = True
        self._on_server_changed()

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
        """Test the connection without closing the dialog."""
        self._start(test=True)

    def _connect(self):
        """Establish connection and close dialog."""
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
            self._show_error(self.key_error, why)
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
                return "Enter the passphrase."
            try:
                state, _why = run_in_thread(dialog, f"Reading {name}…", try_key, path, texts[0])
            except Cancelled:
                return "Not tried: reading the key was cancelled."
            return "" if state == "open" else "This is not the passphrase of the key."

        dialog = AskDialog(
            "Passphrase", f"The key {name} is locked with a passphrase.", "Unlock",
            [("", "", True)], check, "Remember in system keyring", switch_on=True, parent=self,
        )
        dialog.edits[0].setPlaceholderText("Passphrase")
        dialog.edits[0].setAccessibleName(f"Passphrase of {name}")
        if keyring is None:
            dialog.switch.setChecked(False)
            dialog.switch.setEnabled(False)
            dialog.switch.setToolTip(NO_KEYRING)
        if outdated:
            dialog.say("The passphrase remembered for it no longer opens it.")
        if dialog.exec_() != QDialog.Accepted:
            raise Cancelled()
        self._passphrase = dialog.texts()[0]
        # (not remembered: neither is the one before)
        self._keep_passphrase = dialog.switch.isChecked() if keyring is not None else None
        return True

    def _start(self, test, params=None):
        """Connect with ``params`` (the form's if None) in a thread; for a
        ``test``, only say whether it works."""
        if params is None:
            self._parse_target()
            if self._password_wanted and self._auth() == "password" and not self.password_edit.text():
                # (the saved password is on its way: this goes on when it comes)
                self._after_keyring = test
                self.keyring_status.stop()
                self.keyring_status.hide()
                self._set_result("testing" if test else "connecting", "Looking in the keyring…")
                return
            if not self._validate(test):
                return
            self._auth_chosen = True  # (the agent may answer during the waits here)
            if paramiko is None:
                self._set_result("failed", "paramiko is not installed", "pip install paramiko")
                return
            if self._auth() == "key":
                try:
                    if not self._unlock_key(self._key_path()):
                        return
                except Cancelled:
                    self._set_result("idle", "Cancelled")
                    return
            params = self._get_connection_params()
        try:
            thread = _ConnectThread(params, timeout=10.0 if test else 30.0, test=test)
        except SSHConnectionError as e:
            self._set_result("failed", _short_reason(e, params, 10.0), str(e))
            return
        thread.succeeded.connect(self._on_succeeded)
        thread.failed.connect(self._on_failed)
        thread.asked.connect(self._on_asked)
        ConnectionDialog._running.add(thread)
        thread.finished.connect(lambda t=thread: ConnectionDialog._running.discard(t))
        self._attempt = thread
        if test:
            self._set_result("testing", f"Testing {params['host']}…")
        else:
            self._set_result("connecting", f"Connecting to {params['host']}…")
        self.cancel_btn.setEnabled(True)
        thread.start()

    def _remember_secrets(self, thread):
        """After connecting: have the keyring keep the password or passphrase
        if it is to be remembered. (A password the server did not ask for, as
        it took a key, may be a wrong one.)"""
        params = thread.params
        if (
            params.get("password")
            and self.remember_switch.isChecked()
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
        self._rebuild_sidebar()

    def _on_succeeded(self, result):
        thread = self.sender()
        if thread is not self._attempt:
            return
        self._attempt = None
        if thread.test:
            self._mark_profile(thread, failed=False)
            took = (
                "password" if thread.params.get("password") and not thread.connection.signed_in_by_key
                else "key"
            )
            self._set_result("ok", f"Reachable · {thread.rtt_ms} ms · {took} accepted")
            return
        self._remember_secrets(thread)
        ConnectionDialog._made.add(result)
        if self.save_switch.isChecked():
            self._save_form_profile()
        self._mark_profile(thread, failed=False)
        saved = 0 <= self._selected < len(self._profiles)
        self._save_state(last_profile=self._profiles[self._selected].name if saved else None)
        self._ssh_connection = result
        self._set_result("idle")
        self.connectionEstablished.emit(result)
        self.accept()

    def _on_asked(self, question):
        """The server asks for more than the key or password: a code, say."""
        thread = self.sender()
        if thread is not self._attempt:
            return
        self._asking = AskDialog(
            f"Sign in to {question.server}",
            question.text or f"{question.server} asks for more to sign in.", "Sign in",
            [(text.strip().rstrip(":"), "", not shown) for text, shown in question.questions],
            parent=self,
        )
        if self._asking.exec_() == QDialog.Accepted:
            question.answers = self._asking.texts()
        elif thread is self._attempt:  # (and the time for it was not up)
            self._cancel()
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
            self._set_result("idle", "Check the server’s key to go on")  # (the wait is now on the user)
            if self._trust(error):
                try:
                    trust_host_key(error.hostname, error.key)
                except OSError as e:
                    self._set_result("failed", "Couldn’t save the server’s key", str(e))
                    return
                self._start(thread.test, thread.params)
                return
            self._set_result("failed", "Server key not trusted", str(error))
            return
        self._mark_profile(thread, failed=True)
        self._show_failure(error, thread.params, thread.timeout)

    def _show_failure(self, error, params, timeout):
        self._set_result("failed", _short_reason(error, params, timeout), str(error))
        if isinstance(error, HostKeyChanged):
            show_warning(self, "The server’s key has changed", str(error))
        elif "Password rejected" in self.result_label.text():
            self.password_edit.selectAll()
            self.password_edit.setFocus()

    def _trust(self, error):
        """Whether the user trusts the key of a server not known yet, shown
        to compare before anything is sent to it."""
        asked_for = self.host_edit.text().strip() if error.gateway else ""
        return TrustDialog(error, asked_for, self).exec_() == QDialog.Accepted

    def _cancel(self):
        """Stop connecting or testing, or (when not) close the dialog."""
        if self._attempt is not None:
            self._abandon()
            self._set_result("idle", "Cancelled")
        elif self._after_keyring is not None:
            self._after_keyring = None  # (the password is still filled in)
            self._set_result("idle", "Cancelled")
            self._show_keyring_wait()
        else:
            self.reject()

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
        """Close (Cancel when not connecting, Escape, the title bar's close),
        dropping a connection being made."""
        self._abandon()
        self._after_keyring = None
        self._busy_timer.stop()
        super().reject()

    def get_connection(self) -> Optional[SSHConnection]:
        """Get the established connection (after dialog accepted)."""
        return self._ssh_connection
