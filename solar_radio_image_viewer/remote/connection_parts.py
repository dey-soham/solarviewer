"""
Pieces of the connection dialog: the list of saved servers, what a key file is
and what opens it, and the small windows that ask for a line of text (a name, a
passphrase), for the trust in a server's key, and which hosts of ~/.ssh/config
to add.
"""

import re
import time

from PyQt5.QtCore import QEvent, QPointF, QRectF, QSize, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QGuiApplication, QPainter, QPen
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
    QToolButton,
    QWidget,
)

from ..ui.styles import SPACE_S, SPACE_XS, set_tone, theme_manager, themed
from ..ui.widgets import button_bar, dialog_layout
from .browser_parts import ElidedLabel, SmallLink, WrappedLabel, icon

try:
    import paramiko
except ImportError:  # (connecting then says so)
    paramiko = None


# --------------------------------------------------------- saved servers ----


def relative_time(stamp):
    """"Used 3 days ago" for a time.time() ``stamp`` (0: never)."""
    if not stamp:
        return "Never used"
    seconds = max(0, time.time() - stamp)
    for size, unit in ((86400 * 365, "year"), (86400 * 30, "month"), (86400 * 7, "week"),
                       (86400, "day"), (3600, "hour"), (60, "minute")):
        if seconds >= size:
            n = int(seconds // size)
            return f"Used {n} {unit}{'s' if n != 1 else ''} ago"
    return "Used just now"


def account(host, port=0, username=""):
    """A server and the user on it as one text, "me@server:2222"."""
    host = host.rsplit("@", 1)[-1]
    host = f"[{host}]" if ":" in host and port not in (0, 22) else host
    return f"{username + '@' if username else ''}{host}{f':{port}' if port not in (0, 22) else ''}"


class Mark(QWidget):
    """A 7px dot, or a check, in one palette colour (a profile's state, a
    result's), read when painted so that it follows the theme."""

    def __init__(self, colour="border_light", check=False, size=7, parent=None):
        super().__init__(parent)
        self._colour = colour
        self._check = check
        self._size = size
        self.setFixedSize(size if not check else 12, 12)

    def set_state(self, colour, check=False):
        self._colour = colour
        self._check = check
        self.setFixedWidth(12 if check else self._size)
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        colour = QColor(theme_manager.palette[self._colour])
        if self._check:
            painter.setPen(QPen(colour, 1.8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            painter.drawPolyline(QPointF(1.5, 6.5), QPointF(4.8, 9.5), QPointF(10.2, 3))
        else:
            painter.setPen(Qt.NoPen)
            painter.setBrush(colour)
            d = self._size
            painter.drawEllipse(QRectF(0, (self.height() - d) / 2, d, d))
        painter.end()


class ServerRow(QFrame):
    """One saved server: a status dot, its name over a muted line, and a ⋯
    menu on hover. Click selects it, double-click connects."""

    clicked = pyqtSignal(int)
    doubleClicked = pyqtSignal(int)
    renameRequested = pyqtSignal(int)
    duplicateRequested = pyqtSignal(int)
    deleteRequested = pyqtSignal(int)
    copyRequested = pyqtSignal(int)

    def __init__(self, index, profile, state, parent=None):
        super().__init__(parent)
        self.index = index
        self.setObjectName("ProfileRow")
        self.setCursor(Qt.PointingHandCursor)
        layout = QGridLayout(self)
        layout.setContentsMargins(6, 7, 6, 7)
        layout.setHorizontalSpacing(8)
        layout.setVerticalSpacing(1)
        layout.setColumnStretch(1, 1)

        mark = Mark({"connected": "status_on", "failed": "status_off"}.get(state, "border_light"))
        layout.addWidget(mark, 0, 0)

        self._where = account(profile.host, profile.port, profile.username)
        self._used = relative_time(profile.last_used)
        self.name = ElidedLabel(profile.name)
        self.name.setObjectName("DetailValue")
        self.sub = ElidedLabel(self._used)
        self.sub.setObjectName("Meta")
        layout.addWidget(self.name, 0, 1)
        layout.addWidget(self.sub, 1, 1)
        said = {"connected": "Connected", "failed": "The last attempt failed"}.get(state)
        self.setToolTip("\n".join([
            profile.name, self._where, " · ".join(filter(None, (said, self._used))),
            "Double-click to connect",
        ]))

        self.more = QToolButton()
        self.more.setAutoRaise(True)
        self.more.setCursor(Qt.PointingHandCursor)
        self.more.setFixedSize(24, 24)
        self.more.setIconSize(QSize(14, 14))
        self.more.setFocusPolicy(Qt.NoFocus)  # (the menu key opens the same menu)
        themed(self.more, lambda palette: self.more.setIcon(icon("more", palette, 14)))
        self.more.setToolTip("Rename, duplicate or delete this server")
        self.more.setAccessibleName(f"More about {profile.name}")
        policy = self.more.sizePolicy()
        policy.setRetainSizeWhenHidden(True)
        self.more.setSizePolicy(policy)
        self.more.clicked.connect(lambda: self.open_menu())
        layout.addWidget(self.more, 0, 2, 2, 1)
        self._selected = False
        self.set_selected(False)

    def set_selected(self, selected, focused=False):
        """The server in the form: its line says where it is. ``focused``:
        the keyboard is in the list."""
        self._selected = selected
        self.setProperty("selected", "true" if selected else "false")
        self.setProperty("focused", "true" if selected and focused else "false")
        self.style().unpolish(self)
        self.style().polish(self)
        self.sub.setText(self._where if selected else self._used)
        self.more.setVisible(selected or self.underMouse())

    def open_menu(self, pos=None):
        menu = QMenu(self)
        menu.addAction("Connect", lambda: self.doubleClicked.emit(self.index))
        menu.addSeparator()
        menu.addAction("Rename…\tF2", lambda: self.renameRequested.emit(self.index))
        menu.addAction("Duplicate", lambda: self.duplicateRequested.emit(self.index))
        menu.addAction("Copy ssh command", lambda: self.copyRequested.emit(self.index))
        menu.addSeparator()
        menu.addAction("Delete…\tDel", lambda: self.deleteRequested.emit(self.index))
        menu.exec_(pos or self.more.mapToGlobal(self.more.rect().bottomLeft()))

    def contextMenuEvent(self, event):
        self.open_menu(event.globalPos())

    def enterEvent(self, event):
        self.more.show()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.more.setVisible(self._selected)
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.clicked.emit(self.index)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.doubleClicked.emit(self.index)


class ServerList(QWidget):
    """The rows of the saved servers: one stop for the keyboard, in which Up
    and Down choose, F2 renames, Delete deletes and the menu key opens the
    menu (Enter connects, as anywhere in the dialog)."""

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


# --------------------------------------------------------- small windows ----


class SnugDialog(QDialog):
    """A dialog at least as tall as its wrapped lines need at the width it
    has: Qt itself sees only to the width, and squeezes them."""

    def event(self, event):
        done = super().event(event)
        if event.type() in (QEvent.LayoutRequest, QEvent.Resize) and self.layout() is not None:
            self.setMinimumHeight(max(0, self.layout().totalHeightForWidth(self.width())))
        return done


class AskDialog(SnugDialog):
    """Asks for a line of text, or several: ``fields`` are (label, value,
    secret). ``check(texts)`` says what is wrong with them, or "": the window
    stays until they are right. ``switch`` is the text of a switch under them,
    shown with ``switch_on`` its state."""

    def __init__(self, title, text, verb, fields, check=None, switch="", switch_on=False, parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self._check = check
        layout = dialog_layout(self)
        if text:
            layout.addWidget(WrappedLabel(text))
        self.edits = []
        for name, value, secret in fields:
            edit = QLineEdit(value)
            if secret:
                edit.setEchoMode(QLineEdit.Password)
            edit.textEdited.connect(self._say_nothing)
            if name:
                label = WrappedLabel(name, "Hint")
                label.setBuddy(edit)
                layout.addWidget(label)
            edit.setAccessibleName(name or title)
            layout.addWidget(edit)
            self.edits.append(edit)
        self.error = WrappedLabel()
        set_tone(self.error, "error")
        self.error.hide()
        layout.addWidget(self.error)
        self.switch = None
        if switch:
            self.switch = QCheckBox(switch)
            self.switch.setObjectName("Switch")
            self.switch.setChecked(switch_on)
            layout.addWidget(self.switch)
        layout.addStretch()
        layout.addWidget(button_bar(primary=(verb, self.accept), secondary=("Cancel", self.reject))[0])
        self.setMinimumWidth(380)
        self.resize(380, 0)  # (no taller than it needs)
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


class TrustDialog(SnugDialog):
    """Shows the key of a server that is not known yet, to be compared before
    anything is sent to it."""

    def __init__(self, error, on_the_way_to="", parent=None):
        super().__init__(parent)
        self.setWindowTitle("Unknown server")
        layout = dialog_layout(self)
        layout.addWidget(WrappedLabel(f"Is this {error.hostname}?", "SectionTitle"))
        what = f"the gateway to {on_the_way_to}" if on_the_way_to else "this server"
        kind = error.key.get_name()  # ssh-ed25519, ecdsa-sha2-nistp256, ssh-rsa
        layout.addWidget(WrappedLabel(
            f"SolarViewer does not know {what} yet. The {kind} key it shows has this fingerprint:"
        ))
        layout.addWidget(self._field(error.fingerprint, "Copy the fingerprint"))
        file = next((k for k in ("ed25519", "ecdsa") if k in kind), "rsa")
        layout.addWidget(WrappedLabel(
            "Compare it with the one the server's administrators give, or with what this "
            "prints on the server. If it differs, somebody may be posing as the server."
        ))
        layout.addWidget(self._field(
            f"ssh-keygen -lf /etc/ssh/ssh_host_{file}_key.pub", "Copy the command"
        ))
        layout.addStretch()
        box = QDialogButtonBox()
        trust = box.addButton("Trust and connect", QDialogButtonBox.AcceptRole)
        trust.setAutoDefault(False)
        trust.clicked.connect(self.accept)
        cancel = box.addButton("Cancel", QDialogButtonBox.RejectRole)
        cancel.clicked.connect(self.reject)
        layout.addWidget(box)
        cancel.setDefault(True)  # (Enter pressed without reading trusts nothing)
        cancel.setFocus()
        self.resize(480, 0)

    def _field(self, text, tip):
        field = QFrame()
        field.setObjectName("Field")
        row = QHBoxLayout(field)
        row.setContentsMargins(SPACE_S, SPACE_XS, SPACE_XS, SPACE_XS)
        label = QLabel(text)
        label.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        row.addWidget(label, 1)
        copy = SmallLink("Copy", lambda: QGuiApplication.clipboard().setText(text))
        copy.setToolTip(tip)
        row.addWidget(copy)
        return field


class ImportDialog(SnugDialog):
    """Pick hosts of ~/.ssh/config to add as saved servers: ``hosts`` are
    (name, what it stands for)."""

    def __init__(self, hosts, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Import from ~/.ssh/config")
        layout = dialog_layout(self)
        layout.addWidget(WrappedLabel(
            "Hosts to add to the saved servers. Their address, port, user and gateways stay in "
            "~/.ssh/config."
        ))
        self.all_box = QCheckBox()
        self.all_box.setToolTip("Tick or untick every host")
        self.all_box.clicked.connect(self._set_all)
        layout.addWidget(self.all_box)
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
        layout.addWidget(self.list, 1)
        box, buttons = button_bar(primary=("Add", self.accept), secondary=("Cancel", self.reject))
        self.add_btn = buttons["Add"]
        layout.addWidget(box)
        self._update()
        self.resize(420, 380)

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
        self.all_box.setText(f"{chosen} of {total}" if total > 1 else "1 host")
        self.add_btn.setEnabled(bool(chosen))
        self.add_btn.setToolTip("Add them to the saved servers" if chosen else "Tick a host first")
