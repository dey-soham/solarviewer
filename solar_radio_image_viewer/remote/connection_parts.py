"""
Pieces of the window that connects to a server: the cards of the saved servers,
what a key file is and what opens it, what went wrong and what to do about it, and
the small windows that ask for a line of text (a name, a code, a passphrase),
whether this is the right computer, and which servers of ~/.ssh/config to add.
"""

import getpass
import os
import re
import time

from PyQt5.QtCore import QEvent, Qt, pyqtSignal
from PyQt5.QtGui import QGuiApplication
from PyQt5.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..ui.controls import Section
from ..ui.icons import set_icon
from ..ui.styles import SPACE_L, SPACE_M, SPACE_S, SPACE_XL, SPACE_XS, set_mono, set_tone
from ..ui.widgets import ElidedLabel, button_bar
from .browser_parts import WrappedLabel
from .ssh_manager import CODE_ASKED, HostKeyChanged, LoginRefused

try:
    import paramiko
except ImportError:  # (connecting then says so)
    paramiko = None


# --------------------------------------------------------- saved servers ----


def relative_time(stamp):
    """"3 days ago" for a time.time() ``stamp`` (0: never)."""
    if not stamp:
        return "Never used"
    seconds = max(0, time.time() - stamp)
    for size, unit in ((86400 * 365, "year"), (86400 * 30, "month"), (86400 * 7, "week"),
                       (86400, "day"), (3600, "hour"), (60, "minute")):
        if seconds >= size:
            n = int(seconds // size)
            return f"{n} {unit}{'s' if n != 1 else ''} ago"
    return "Just now"


def account(host, port=0, username=""):
    """A server and the user on it as one text, "me@server:2222"."""
    host = host.rsplit("@", 1)[-1]
    host = f"[{host}]" if ":" in host and port not in (0, 22) else host
    return f"{username + '@' if username else ''}{host}{f':{port}' if port not in (0, 22) else ''}"


class ServerCard(QFrame):
    """One saved server: its name, and at the right of it when it was last used,
    or that it is connected, over who signs in where. A click connects; the
    button that comes with the pointer opens the menu, as the right one does."""

    HIGH = 56
    chosen = pyqtSignal(int)  # a click, or "Connect"
    editRequested = pyqtSignal(int)
    renameRequested = pyqtSignal(int)
    duplicateRequested = pyqtSignal(int)
    deleteRequested = pyqtSignal(int)
    copyRequested = pyqtSignal(int)

    def __init__(self, index, profile, state, parent=None):
        super().__init__(parent)
        self.index = index
        self.setObjectName("ServerRow")
        self.setFixedHeight(self.HIGH)
        layout = QGridLayout(self)
        layout.setContentsMargins(SPACE_M - 2, 5, SPACE_S - 2, 7)  # (its edge, for the keys, is 2)
        layout.setHorizontalSpacing(SPACE_S)
        layout.setVerticalSpacing(0)
        layout.setColumnStretch(0, 1)
        layout.setRowMinimumHeight(0, 24)

        self.name = ElidedLabel(profile.name, role="Strong", mode=Qt.ElideRight)
        self.where = ElidedLabel(
            account(profile.host, profile.port, profile.username), role="Caption", mode=Qt.ElideRight
        )
        when = relative_time(profile.last_used)
        self.when = QLabel({"connected": "Connected", "failed": "Last try failed"}.get(state, when))
        self.when.setObjectName("Caption")
        if state == "connected":
            set_tone(self.when, "success")
        self.when.setContentsMargins(0, 0, SPACE_XS, 0)
        self.more = QToolButton()
        self.more.setObjectName("RowButton")
        self.more.setFixedSize(24, 24)
        set_icon(self.more, "ellipsis")
        self.more.setFocusPolicy(Qt.NoFocus)  # (the menu key opens the same menu)
        self.more.setToolTip("Edit, rename, duplicate or delete this server")
        self.more.setAccessibleName(f"More about {profile.name}")
        self.more.clicked.connect(lambda: self.open_menu())
        self.more.hide()
        layout.addWidget(self.name, 0, 0)
        for one_or_the_other in (self.when, self.more):  # (see _pointed_at)
            layout.addWidget(one_or_the_other, 0, 1, Qt.AlignRight | Qt.AlignVCenter)
        layout.addWidget(self.where, 1, 0, 1, 2)
        self.setToolTip("\n".join(filter(None, [
            f"{profile.name}: {self.where.fullText()}",
            {"connected": "Connected now", "failed": "The last attempt to connect failed"}.get(state, ""),
            f"Last used {when.lower()}" if profile.last_used else when,
            "Click to connect",
        ])))
        self.set_selected(False)

    def set_selected(self, selected, focused=False):
        """It is the one that is shown beside the list. ``focused``: the
        keyboard is in the list."""
        self.setProperty("selected", "true" if selected else "false")
        self.setProperty("focused", "true" if selected and focused else "false")
        self.style().unpolish(self)
        self.style().polish(self)

    def open_menu(self, pos=None):
        menu = QMenu(self)
        menu.setAttribute(Qt.WA_DeleteOnClose)
        for text, signal in (
            ("Connect", self.chosen), ("Edit…", self.editRequested), (None, None),
            ("Rename…\tF2", self.renameRequested), ("Duplicate", self.duplicateRequested),
            ("Copy ssh command", self.copyRequested), (None, None), ("Delete…\tDel", self.deleteRequested),
        ):
            if text is None:
                menu.addSeparator()
            else:
                menu.addAction(text, lambda signal=signal: signal.emit(self.index))
        menu.popup(pos or self.more.mapToGlobal(self.more.rect().bottomLeft()))

    def contextMenuEvent(self, event):
        self.open_menu(event.globalPos())

    def _pointed_at(self, there):
        """The button for the menu stands where it says when, which its tooltip says too."""
        self.more.setVisible(there)
        self.when.setVisible(not there)

    def enterEvent(self, event):
        self._pointed_at(True)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._pointed_at(False)
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.rect().contains(event.pos()):
            self.chosen.emit(self.index)


class ServerList(QWidget):
    """The cards of the saved servers: one stop for the keyboard, in which Up
    and Down choose, F2 renames, Delete deletes and the menu key opens the
    menu (Enter connects, as anywhere in the window)."""

    marks_focus = True  # (ui.focus_ring lays no ring round it)
    keyPressed = pyqtSignal(int)
    menuRequested = pyqtSignal()
    focusChanged = pyqtSignal()

    KEYS = (Qt.Key_Up, Qt.Key_Down, Qt.Key_Home, Qt.Key_End, Qt.Key_F2, Qt.Key_Delete)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName("Saved servers")

    def keyPressEvent(self, event):
        if event.key() in self.KEYS:
            self.keyPressed.emit(event.key())
        else:
            super().keyPressEvent(event)

    def contextMenuEvent(self, event):
        self.menuRequested.emit()

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self.focusChanged.emit()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.focusChanged.emit()


# ------------------------------------------------------------- key files ----


def _load_key(path, passphrase):
    """Why each kind of key paramiko knows is not what ``path`` holds, or []
    if one is."""
    said = []
    for kind in (paramiko.Ed25519Key, paramiko.ECDSAKey, paramiko.RSAKey):
        try:
            kind.from_private_key_file(path, password=passphrase or None)
            return []
        except Exception as e:
            said.append(e)
    return said


def try_key(path, passphrase=""):
    """Whether the private key file at ``path`` can be signed in with, as
    (state, why): "open"; "locked" if it needs a passphrase, "wrong" if not
    the one given; "unusable", and why. (Slow: a passphrase is made to be.)"""
    if path.endswith("-cert.pub"):  # (a certificate: its key is beside it)
        path = path[: -len("-cert.pub")]
    said = _load_key(path, None)
    if not said:
        return "open", ""
    if any(isinstance(e, paramiko.PasswordRequiredException) for e in said):
        if not passphrase:
            return "locked", ""
        return ("wrong" if _load_key(path, passphrase) else "open"), ""
    return "unusable", _not_usable(path)


def _not_usable(path):
    """What the file at ``path`` is instead of a private key to sign in with."""
    try:
        with open(path, "rb") as f:
            head = f.read(200)
    except OSError as e:
        return f"The key file cannot be read: {e.strerror}."
    if re.match(rb"(ssh|ecdsa|sk)-\S+ ", head):
        return "This is the public key. Choose the private one, in the file without “.pub”."
    if head.startswith(b"PuTTY"):
        return "This is a PuTTY key. Export it from PuTTYgen as an OpenSSH key to use it here."
    if re.search(rb"BEGIN (ENCRYPTED )?PRIVATE KEY", head):
        return f"This key is in the PKCS#8 format. “ssh-keygen -p -f {path}” rewrites it as one that can be used."
    if b"PRIVATE KEY" in head:
        return "This kind of key cannot be used from its file. Add it to the SSH agent (ssh-add) instead."
    return "This is not a private key."


# ------------------------------------------------------- what went wrong ----


def _kind(error, params):
    """What kind of failure ``error`` is (an exception, or the text of one), met
    by somebody who connected with ``params``: a key of _IN_SHORT and _AT_LENGTH,
    "said" if it says itself what to do, or ""."""
    text = str(error).lower()
    if isinstance(error, HostKeyChanged):
        return "changed"
    if text.startswith("the gateway") or getattr(error, "gateway", "") or (
        isinstance(error, LoginRefused) and not text.startswith("authentication failed")
    ):
        return "said"  # (it names the gateway, or what only the user can put right)
    if "timed out" in text or "timeout" in text:
        return "silent"
    if "temporary failure" in text or "network is unreachable" in text or "network is down" in text:
        return "offline"
    if any(words in text for words in ("name or service", "nodename", "getaddrinfo", "resolve", "not known")):
        return "unknown"
    # (paramiko's, one for each address it has; what a connection remembers of a failure is only its text)
    tried = getattr(getattr(error, "__cause__", None), "errors", None) or {}
    if "no route to host" in text or any("no route" in str(e).lower() for e in tried.values()):
        return "no way"
    if "refused" in text or "unable to connect" in text:
        return "refused"
    if "protocol banner" in text:
        return "no ssh"
    ways = re.search(r"allowed types: (.*)", text)
    if ways:  # (some of the ways to sign in are not open there at all)
        by_password = "password" in ways[1] or "keyboard-interactive" in ways[1]
        if params.get("password") and not by_password:
            return "no passwords"
        if not params.get("password") and "publickey" not in ways[1]:
            return "no keys"
    if "auth" in text:
        return "password" if params.get("password") else "key" if params.get("key_path") else "keys"
    return ""


_IN_SHORT = {
    "changed": "The key of the server has changed",
    "silent": "No answer within {seconds:.0f} s",
    "offline": "This computer is offline",
    "unknown": "No computer has this name",
    "no way": "The server cannot be reached from this network",
    "refused": "The server takes no SSH connections",
    "no ssh": "What answers there is not an SSH server",
    "no passwords": "The server takes no passwords, only keys",
    "no keys": "The server takes a password, not a key",
    "password": "The password was not accepted for {user}",
    "key": "The key was not accepted for {user}",
    "keys": "No key of this computer was accepted for {user}",
}
_INSIDE = "It may only be reachable from inside its institute, or over a VPN"
# ... and the way out of it, as ConnectionDialog shows it: "again", "retype" the password, sign in
# with a "key" or the "password", change the "port", or what to do about a key that has "changed"
_AT_LENGTH = {
    "changed": ("The key of {host} is not the one it had before, so nothing was sent to it.", "changed"),
    "silent": ("{host} did not answer within {seconds:.0f} s. " + _INSIDE + ", or be switched off.", "again"),
    "offline": ("This computer seems to be offline. Connect it to the network, then try again.", "again"),
    "unknown": (
        "No computer has the name {host}. Check how it is spelt. Some names are only known inside an institute, "
        "or over its VPN.", "again",
    ),
    "no way": ("There is no way to {host} from the network this computer is on. " + _INSIDE + ".", "again"),
    "refused": ("{host} is there, but takes no SSH connections{at_port}. Ask those who run it for the port.", "port"),
    "no ssh": ("What answers at {host}{at_port} is not an SSH server. Check the address and the port.", "port"),
    "no passwords": ("{host} takes no passwords, only keys.", "key"),
    "no keys": ("{host} takes a password, not a key.", "password"),
    "password": (
        "{host} did not accept this password for {user}. Check the user name too, then type the password again.",
        "retype",
    ),
    "key": (
        "{host} did not accept the key {key} for {user}. The server has to know it: its public half, {key}.pub, "
        "belongs in the file ~/.ssh/authorized_keys there.", "password",
    ),
    "keys": ("{host} did not accept any key of this computer for {user}.", "password"),
}


def _filled(text, params, timeout):
    port = params.get("port")
    return text.format(
        host=params.get("host") or "the server", user=params.get("username") or getpass.getuser(), seconds=timeout,
        key=os.path.basename(params.get("key_path") or ""), at_port=f" on port {port}" if port else "",
    )


def _own_words(error):
    """What ``error`` says itself, without what is only for programmers."""
    text = str(error).strip() or type(error).__name__
    first = re.sub(r"^(SSH error|Connection failed):\s*(\[Errno [^\]]*\]\s*)?", "", text.splitlines()[0])
    return first if len(first) <= 160 else first[:157] + "…"


def in_short(error, params, timeout):
    """Why a connection failed, in a few words for one line."""
    kind = _kind(error, params)
    if kind == "said":
        text = str(error).strip()
        return text if ". " in text else text.rstrip(".")
    return _filled(_IN_SHORT[kind], params, timeout) if kind else _own_words(error)


def what_to_do(error, params, timeout):
    """(what went wrong and what to do about it, the way out, as _AT_LENGTH has
    it), for the window somebody connects in."""
    kind = _kind(error, params)
    if kind == "said":
        return str(error).strip(), "again"
    if not kind:
        return f"{params.get('host')} could not be connected to: {_own_words(error)}", "again"
    text, way = _AT_LENGTH[kind]
    return _filled(text, params, timeout), way


# --------------------------------------------------------- small windows ----


class SnugDialog(QDialog):
    """A window that asks something, as those of ui.errors look: its subject as a
    heading, what there is to say of it, what the answer takes (add it to
    ``body``), and the buttons. It is as tall as its wrapped lines need at the
    width it has: Qt itself sees only to the width, and squeezes them."""

    def __init__(self, title, heading, text="", parent=None, wide=400):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACE_XL, SPACE_XL, SPACE_XL, SPACE_L)
        layout.setSpacing(0)
        self.heading = WrappedLabel(heading, "Heading")
        layout.addWidget(self.heading)
        layout.addSpacing(SPACE_S)
        self.body = QVBoxLayout()
        self.body.setSpacing(SPACE_M)
        layout.addLayout(self.body, 1)
        layout.addSpacing(SPACE_XL)
        if text:
            self.body.addWidget(WrappedLabel(text))
        self.setMinimumWidth(min(wide, 400))
        self.resize(wide, 0)  # (no taller than it needs)

    def event(self, event):
        done = super().event(event)
        if event.type() in (QEvent.LayoutRequest, QEvent.Resize) and self.layout() is not None:
            self.setMinimumHeight(max(0, self.layout().totalHeightForWidth(self.width())))
        return done


class AskDialog(SnugDialog):
    """Asks for a line of text, or several: ``fields`` are (label, value,
    secret). ``check(texts)`` says what is wrong with them, or "": the window
    stays until they are right. ``remember`` is the text of a box to tick under
    them, ticked at first."""

    def __init__(self, title, heading, text, verb, fields, check=None, remember="", parent=None):
        super().__init__(title, heading, text, parent)
        self._check = check
        self.edits = []
        for name, value, secret in fields:
            edit = QLineEdit(value)
            if secret:
                edit.setEchoMode(QLineEdit.Password)
            edit.textEdited.connect(self._say_nothing)
            edit.setAccessibleName(name or title)
            pair = QVBoxLayout()
            pair.setSpacing(SPACE_XS)
            if name:
                label = WrappedLabel(name, "Label")
                label.setBuddy(edit)
                pair.addWidget(label)
            pair.addWidget(edit)
            self.body.addLayout(pair)
            self.edits.append(edit)
        self.error = WrappedLabel()
        set_tone(self.error, "error")
        self.error.hide()
        self.body.addWidget(self.error)
        self.remember_box = None
        if remember:
            self.remember_box = QCheckBox(remember)
            self.remember_box.setChecked(True)
            self.body.addWidget(self.remember_box)
        self.layout().addWidget(button_bar(primary=(verb, self.accept), secondary=("Cancel", self.reject))[0])
        self.edits[0].selectAll()
        self.edits[0].setFocus()

    def texts(self):
        return [edit.text() for edit in self.edits]

    def _say_nothing(self):
        self.error.hide()

    def say(self, text):
        """Show what is wrong, the field ready to be typed over."""
        self.error.setText(text)
        self.error.show()
        self.edits[0].selectAll()
        self.edits[0].setFocus()

    def accept(self):
        wrong = self._check(self.texts()) if self._check else ""
        if wrong:
            self.say(wrong)
        else:
            super().accept()


def ask_for_more(question, parent):
    """The window for what a server asks besides a key or password: ``question``
    has its ``server``, the ``text`` that it sends and its ``questions``,
    (question, whether what is typed shows)."""
    code = any(CODE_ASKED.search(asked) for asked, _shown in question.questions)
    return AskDialog(
        f"Sign in to {question.server}",
        f"{question.server} asks for {'a code' if code else 'more to sign in'}",
        question.text or ("The one from the app on your phone, your token or a message." if code else ""),
        "Sign in",
        [(asked.strip().rstrip(":"), "", not shown) for asked, shown in question.questions],
        parent=parent,
    )


def _plainly(hostname):
    """A server as known_hosts names it ("[spider.org]:2222"), without the brackets."""
    return hostname.replace("[", "").replace("]", "")


class _ToCopy(QFrame):
    """A line of text to compare or to paste, with a button that copies it. One that
    ``wraps`` takes as many lines as it needs."""

    def __init__(self, text, tip, wraps=False):
        super().__init__()
        self.setObjectName("Field")
        row = QHBoxLayout(self)
        row.setContentsMargins(SPACE_S + 2, SPACE_XS if wraps else 0, 1, SPACE_XS if wraps else 0)
        row.setSpacing(SPACE_XS)
        label = set_mono(QLabel(text), small=True)
        label.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        label.setSizePolicy(label.sizePolicy().Ignored, label.sizePolicy().verticalPolicy())
        label.setWordWrap(wraps)
        row.addWidget(label, 1)
        self.button = QToolButton()
        self.button.setObjectName("RowButton")
        self.button.setFixedSize(24, 24)
        self.button.setToolTip(tip)
        self.button.setAccessibleName(tip)
        set_icon(self.button, "copy")
        self.button.clicked.connect(lambda: self._copy(text))
        row.addWidget(self.button)

    def _copy(self, text):
        QGuiApplication.clipboard().setText(text)
        set_icon(self.button, "check", ink="success")


class TrustDialog(SnugDialog):
    """Whether the computer that answers is the right one: the key it shows is
    not known yet, and there to be compared before anything is sent to it."""

    def __init__(self, error, on_the_way_to="", parent=None):
        super().__init__("New server", "Is this the right computer?", parent=parent, wide=480)
        way = f", which is on the way to {on_the_way_to}" if on_the_way_to else ""
        self.body.addWidget(WrappedLabel(
            f"This computer has never connected to {_plainly(error.hostname)} before{way}. It answered with a key that no "
            "other computer can show. This is the fingerprint of the key:"
        ))
        kind = error.key.get_name()  # ssh-ed25519, ecdsa-sha2-nistp256, ssh-rsa
        self.body.addWidget(_ToCopy(error.fingerprint, "Copy the fingerprint"))
        self.body.addWidget(WrappedLabel(
            "Compare it with the one that your institute gives for the server: on its web pages, or when you ask those "
            "who run it. If the two differ, another computer is posing as the server. Nothing was sent to it yet."
        ))
        file = next((k for k in ("ed25519", "ecdsa") if k in kind), "rsa")
        there = Section("On the server itself", fold="connect/fingerprint")
        there.body.addWidget(WrappedLabel(f"Its key is of the kind {kind}. This command shows the fingerprint there:", "Hint"))
        there.body.addWidget(_ToCopy(f"ssh-keygen -lf /etc/ssh/ssh_host_{file}_key.pub", "Copy the command"))
        self.body.addWidget(there)
        self.body.addStretch()
        box = QDialogButtonBox()
        trust = box.addButton("Yes, connect", QDialogButtonBox.AcceptRole)
        trust.setAutoDefault(False)
        trust.clicked.connect(self.accept)
        cancel = QPushButton("Cancel")
        cancel.setObjectName("PlainButton")
        cancel.clicked.connect(self.reject)
        box.addButton(cancel, QDialogButtonBox.RejectRole)
        box.layout().setSpacing(SPACE_S)
        self.layout().addWidget(box)
        cancel.setDefault(True)  # (Enter pressed without reading trusts nothing)
        cancel.setFocus()


class ChangedKeyDialog(SnugDialog):
    """What to do about a server that shows another key than the one trusted before."""

    def __init__(self, error, parent=None):
        super().__init__("Connect to a server", "The key of the server has changed", parent=parent, wide=480)
        self.body.addWidget(WrappedLabel(
            f"{_plainly(error.hostname)} shows another key than the one it had when it was trusted. Somebody may be "
            "posing as the server: ask those who run it before you connect. Nothing was sent to it."
        ))
        if error.commands:
            these = "these commands" if len(error.commands) > 1 else "this command"
            self.body.addWidget(WrappedLabel(
                f"If they confirm that it was set up again, remove its old key with {these} in a terminal, then connect again."
            ))
        for command in error.commands:
            self.body.addWidget(_ToCopy(command, "Copy the command", wraps=True))
        self.body.addStretch()
        box, buttons = button_bar(primary=("Close", self.accept))
        self.layout().addWidget(box)
        buttons["Close"].setFocus()  # (not in the command)


class ImportDialog(SnugDialog):
    """Pick servers of ~/.ssh/config to add to the saved ones: ``hosts`` are
    (name, what it stands for)."""

    def __init__(self, hosts, parent=None):
        super().__init__(
            "Add servers", "Servers of ~/.ssh/config",
            "Those ticked are added to the saved servers. Address, port, user name and gateway stay in that file.",
            parent,
        )
        self.all_box = QCheckBox()
        self.all_box.setToolTip("Tick or untick them all")
        self.all_box.clicked.connect(self._set_all)
        self.body.addWidget(self.all_box)
        self.list = QListWidget()
        self.list.setTextElideMode(Qt.ElideMiddle)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        for name, what in hosts:
            item = QListWidgetItem(name)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked)
            item.setToolTip(f"{name}\n{what}")
            self.list.addItem(item)
        self.list.itemChanged.connect(self._update)
        self.body.addWidget(self.list, 1)
        box, buttons = button_bar(primary=("Add", self.accept), secondary=("Cancel", self.reject))
        self.add_btn = buttons["Add"]
        self.layout().addWidget(box)
        self._update()
        self.resize(420, 400)

    def _items(self):
        return [self.list.item(i) for i in range(self.list.count())]

    def chosen(self):
        return [item.text() for item in self._items() if item.checkState() == Qt.Checked]

    def _set_all(self):
        state = Qt.Unchecked if len(self.chosen()) == self.list.count() else Qt.Checked
        for item in self._items():
            item.setCheckState(state)
        self._update()

    def _update(self, *_):
        chosen, total = len(self.chosen()), self.list.count()
        self.all_box.setCheckState(
            Qt.Checked if chosen == total else Qt.PartiallyChecked if chosen else Qt.Unchecked
        )
        self.all_box.setText(f"{chosen} of {total}" if total > 1 else "1 server")
        self.add_btn.setText(f"Add {chosen}" if chosen > 1 else "Add")
        self.add_btn.setEnabled(bool(chosen))
        self.add_btn.setToolTip("" if chosen else "Tick a server first")
