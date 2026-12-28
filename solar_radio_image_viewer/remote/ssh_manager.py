"""
SSH Connection Manager for SolarViewer Remote Mode.

Provides SSH/SFTP connectivity using paramiko, with support for:
- Key-based and password authentication
- What ~/.ssh/config says of a server, the gateways to it included
- Connection pooling and automatic reconnection
"""

import contextlib
import logging
import getpass
import os
import re
import shlex
import socket
import stat
import threading
import time
from pathlib import Path
from typing import Optional, List, Tuple, Callable
from dataclasses import dataclass

from ..utils.reasons import why_failed
from ..utils.whole_files import whole_file
from .file_cache import discard, partial_path, put_in_place, server_name
from .ssh_config import ProxyProcess, Target, fit_for_a_command, hops, look_up, read_config

logger = logging.getLogger(__name__)

try:
    import paramiko
    from paramiko import SSHClient, SFTPClient
    from paramiko.hostkeys import HostKeyEntry
    from paramiko.sftp import CMD_NAME

    HAS_PARAMIKO = True

    # Suppress verbose paramiko logging (SFTP open/close messages)
    import logging

    logging.getLogger("paramiko.transport.sftp").setLevel(logging.WARNING)
    logging.getLogger("paramiko.transport").setLevel(logging.WARNING)
    # A connection closed on purpose while being made logs its handshake
    # failing, with a traceback: not news (see SSHConnection.abort)
    _ABORTED_LOG = "paramiko.transport.aborted"
    logging.getLogger(_ABORTED_LOG).setLevel(logging.CRITICAL)
except ImportError:
    HAS_PARAMIKO = False
    SSHClient = None
    SFTPClient = None

# SFTP channels a folder (a CASA image) is fetched over at once
DOWNLOAD_CHANNELS = 4

# The user has this long (s) to answer what a server asks while signing in
# (most servers hang up after two minutes)
ANSWER_LIMIT = 300
# A question that is not for the password: for the code of a two-factor login
CODE_ASKED = re.compile(r"code|token|otp|one.?time|pin\b|verif|factor|authenticat", re.IGNORECASE)


def close_later(channel):
    """Close an SSH channel or SFTP session, not waiting: closing one sends a
    message, which waits as long as the network is stalled."""

    def close():
        try:
            channel.close()
        except Exception:
            pass

    threading.Thread(target=close, name="ssh-channel-close", daemon=True).start()


def plain_name(name):
    """``name``, a file's in a folder the server listed, unless it would lead
    out of the folder it is copied to: no server names a file so, and a
    hostile one could have the copy written anywhere."""
    if name in ("", ".", "..") or "/" in name or os.sep in name or "\0" in name:
        raise SSHConnectionError(f"The server sent a file name that is not one: {name!r}")
    return name


def image_date(own, entries):
    """When the CASA image in a folder last changed: the date of its newest
    file, of ``entries`` as SFTP lists them, or ``own``, the folder's, if that
    is later. An image cleaned further, or written to otherwise, keeps the
    date of its folder. (table.lock is left out: reading an image may touch
    it.)"""
    dates = [e.st_mtime or 0 for e in entries if e.filename != "table.lock"]
    return max([own or 0, *dates])


class _CountingReader:
    """A tar stream read from the server, reporting the bytes so far against
    ``total`` (the files' size) to ``progress_callback``."""

    def __init__(self, stream, total, progress_callback):
        self._stream = stream
        self.total = total
        self.count = 0
        self._progress = progress_callback

    def read(self, size=-1):
        data = self._stream.read(size)
        self.count += len(data)
        if self.total:
            self._progress(min(self.count, self.total), self.total)
        return data

    def finish(self):
        total = self.total or self.count
        self._progress(total, total)


class SSHConnectionError(Exception):
    """Exception raised for SSH connection errors."""

    gateway = ""  # the server on the way to the one asked for that it is about


class ConnectionLost(SSHConnectionError):
    """The connection ended under what was waiting on it."""

    def __init__(self):
        super().__init__("The connection to the server was lost")


class LoginRefused(SSHConnectionError):
    """The server refused the login (the password, key or passphrase), or
    its host key is not the trusted one: connecting again with what is
    stored fails the same way, and only the user can put it right."""

    pass


# Servers the user has trusted in SolarViewer, besides ~/.ssh/known_hosts
KNOWN_HOSTS_FILE = Path.home() / ".config" / "solarviewer" / "known_hosts"


class UnknownHostKey(LoginRefused):
    """The server's host key is not known yet; the user must confirm it
    (``trust_host_key``) before connecting."""

    def __init__(self, hostname, key):
        import base64
        import hashlib

        self.hostname = hostname
        self.key = key
        self.fingerprint = "SHA256:" + base64.b64encode(
            hashlib.sha256(key.asbytes()).digest()
        ).decode().rstrip("=")
        super().__init__(
            f"The server {hostname} is not known yet "
            f"({key.get_name()} key {self.fingerprint})."
        )


class HostKeyChanged(LoginRefused):
    """The server's host key is not the one trusted before."""

    def __init__(self, hostname):
        self.hostname = hostname
        self.commands = commands = [
            f"ssh-keygen -R {shlex.quote(hostname)} -f {shlex.quote(str(path))}"
            for path in (Path.home() / ".ssh" / "known_hosts", KNOWN_HOSTS_FILE)
            if _knows(path, hostname)
        ]
        super().__init__(
            f"The key of {hostname} is not the one it had when it was trusted. Somebody "
            "may be posing as the server: ask its administrators before you connect.\n\n"
            "If they confirm that it was set up again, remove its old key with "
            f"{'these commands' if len(commands) > 1 else 'this command'}, then connect again:\n"
            + "\n".join(commands)
        )


def _knows(path, hostname):
    """Whether the known-hosts file at ``path`` has a key of ``hostname``."""
    keys = _HostKeys()
    try:
        keys.load(path)
    except OSError:  # (there is none)
        return False
    return keys.lookup(hostname) is not None


def as_sent(text):
    """``text``, a command or a path, as it goes to the server: in UTF-8, and what is
    none in the name of a file (one of a time before it) byte for byte."""
    return text.encode("utf-8", "surrogateescape")


if HAS_PARAMIKO:

    class _Files(SFTPClient):
        """Paramiko's, for names too that are not UTF-8: it cannot send one, and one in
        a folder kept the whole folder from being listed. Here they are as Python has
        them of this computer's files."""

        def _adjust_cwd(self, path):
            return super()._adjust_cwd(as_sent(path))

        def _request(self, kind, *args):
            kind, answer = super()._request(kind, *args)
            if kind == CMD_NAME:  # (what is in a folder)
                answer.get_text = lambda: answer.get_string().decode("utf-8", "surrogateescape")
            return kind, answer

    class _HostKeys(paramiko.HostKeys):
        """Paramiko's, which does not read a file at all with a line that is no server's key.
        As ssh does, this passes over one: that of a certificate authority, which some
        computing centres have their users add, or one that was cut off. ``revoked`` are
        the keys that a file says are no longer to be trusted."""

        def __init__(self, filename=None):
            self.revoked = set()
            super().__init__(filename)

        def load(self, filename):
            with open(filename, encoding="utf-8", errors="surrogateescape") as file:
                for number, line in enumerate(file, 1):
                    line = line.strip()
                    kind, _, key = line.partition(" ") if line[:1] == "@" else ("", "", line)
                    if key[:1] in ("", "#") or kind not in ("", "@revoked"):
                        continue
                    try:
                        entry = HostKeyEntry.from_line(key, number)
                    except Exception:
                        logger.warning(f"[SSH] Line {number} of {filename} is not the key of a server")
                        continue
                    if entry is not None and kind:
                        self.revoked.add(entry.key.asbytes())
                    elif entry is not None:
                        self._entries.append(entry)

        def drop(self, keys):
            """Trust none of these ``keys`` (as bytes), whatever server has one."""
            self._entries = [entry for entry in self._entries if entry.key.asbytes() not in keys]

    class _AskAboutUnknownHosts(paramiko.MissingHostKeyPolicy):
        """Stop the connection, before any password is sent, so the user can
        check the key of a server neither ~/.ssh/known_hosts nor SolarViewer
        knows. One of the ``revoked`` keys (as bytes) is not asked about."""

        def __init__(self, revoked=()):
            self.revoked = revoked

        def missing_host_key(self, client, hostname, key):
            if key.asbytes() in self.revoked:
                raise LoginRefused(
                    f"The key that {hostname} shows was revoked: ~/.ssh/known_hosts says that it is not to be "
                    "trusted. Ask those who run the server. Nothing was sent to it."
                )
            raise UnknownHostKey(hostname, key)

    class _Transport(paramiko.Transport):
        """Hands what a server asks besides a key or password (a code, a
        second password) to ``ask(text, [(question, shown), ...])``, which
        gives the answers, or None if the user gives up. (paramiko by itself
        asks on the terminal, and takes a password that is the first of two
        steps for the whole.) Without ``ask`` the login ends there."""

        ask = None
        used_password = False  # whether the password given was sent
        _asked = False  # whether the user was

        def open_sftp_client(self):
            return _Files.from_transport(self)

        def auth_interactive(self, username, handler, submethods=""):
            if self.ask is not None:  # (the user takes longer than the server)
                self.auth_timeout = ANSWER_LIMIT
            try:
                return super().auth_interactive(username, handler, submethods)
            except paramiko.BadAuthenticationType:
                raise
            except (paramiko.SSHException, OSError) as e:
                if not self._asked:
                    raise
                late = not self.is_active() or "timeout" in str(e)  # (the server hangs up first)
                raise LoginRefused(
                    "The login was not completed in time. Try again." if late
                    else "The server did not accept what was typed."
                ) from e

        def auth_password(self, username, password, event=None, fallback=True):
            try:
                more = super().auth_password(username, password, fallback=False)
                self.used_password = True
            except paramiko.BadAuthenticationType as e:
                if "keyboard-interactive" not in e.allowed_types:
                    raise
                return self.auth_interactive(username, self._answering(password))
            return self.auth_interactive_dumb(username) if more else more

        def auth_interactive_dumb(self, username, handler=None, submethods=""):
            """The step after a key or password that was right but not all."""
            try:
                return self.auth_interactive(username, self._answering())
            except paramiko.BadAuthenticationType as e:
                if "password" not in e.allowed_types:
                    raise
                [password] = self._answers("", [("Password", False)])
                return super().auth_password(username, password, fallback=False)

        def _answering(self, password=""):
            """What answers the server's questions: the first for a password
            with ``password``, the others as the user does."""
            unused = [password] if password else []

            def answer(title, instructions, questions):
                known = {}
                for number, (question, shown) in enumerate(questions):
                    if unused and not shown and not CODE_ASKED.search(question):
                        known[number] = unused.pop()
                        self.used_password = True
                others = [q for number, q in enumerate(questions) if number not in known]
                text = "\n".join(filter(None, (title.strip(), instructions.strip())))
                typed = iter(self._answers(text, others) if others else ())
                return [known[n] if n in known else next(typed) for n in range(len(questions))]

            return answer

        def _answers(self, text, questions):
            self._asked = True
            answers = self.ask(text, questions) if self.ask is not None else None
            if answers is None:
                self.set_log_channel(_ABORTED_LOG)  # (ended on purpose)
                raise LoginRefused(
                    f"The server asks for more than the key or password to sign in: "
                    f"“{questions[0][0].strip()}”"
                )
            return answers


def trust_host_key(hostname, key):
    """Remember ``key`` as ``hostname``'s host key, in SolarViewer's
    known-hosts file (readable by the user only). An OSError if it cannot
    be written: those it has stay."""
    KNOWN_HOSTS_FILE.parent.mkdir(parents=True, exist_ok=True)
    keys = _HostKeys()
    if KNOWN_HOSTS_FILE.exists():
        keys.load(KNOWN_HOSTS_FILE)
    keys.add(hostname, key.get_name(), key)
    with whole_file(str(KNOWN_HOSTS_FILE)) as unfinished:
        keys.save(unfinished)
        os.chmod(unfinished, 0o600)


def _login_refused(error):
    """Whether ``error`` (of a connect()) is one only the user can put
    right: a refused login, or a host key that is not the trusted one."""
    said = str(error).lower()
    return isinstance(error, LoginRefused) or "refused the login" in said or "authentication" in said


def _as_connection_error(error, gateway=""):
    """``error``, met while connecting, as one of SolarViewer's own;
    ``gateway`` names the server it is about when that is not the one asked
    for but one on the way there."""
    if isinstance(error, SSHConnectionError):
        error.gateway = error.gateway or gateway
        return error
    if isinstance(error, paramiko.PasswordRequiredException):
        plain = LoginRefused(
            f"The key for {gateway or 'the server'} is locked with a passphrase. "
            "Unlock it in the SSH agent (ssh-add)"
            + ("." if gateway else ", or sign in with Key file.")
        )
    elif "no authentication methods" in str(error).lower():  # (nothing to try)
        plain = LoginRefused(
            f"There is no key to sign in to {gateway or 'the server'} with, "
            "neither in the SSH agent nor in ~/.ssh."
        )
    elif isinstance(error, paramiko.AuthenticationException):
        # ("Authentication failed." is all it says of a plain refusal)
        why = "." if str(error).lower().startswith("authentication failed") else f": {error}"
        plain = LoginRefused(
            f"The gateway {gateway} refused the login{why}" if gateway else f"The server refused the login{why}"
        )
    elif gateway:
        found = next(iter((getattr(error, "errors", None) or {}).values()), error)  # (paramiko's, one for each address)
        plain = SSHConnectionError(f"The gateway {gateway} could not be reached: {why_failed(found)}")
    else:  # (in the words of the system: remote.connection_parts goes by them)
        plain = SSHConnectionError(re.sub(r"^\[Errno [^\]]*\] ", "", str(error)) or type(error).__name__)
    plain.gateway = gateway
    return plain


def _transport_for(server, ask):
    """Makes paramiko's connections to ``server``, whose questions go to
    ``ask(server, text, questions)`` (see _Transport), if given."""

    def make(*args, **kwargs):
        transport = _Transport(*args, **kwargs)
        if ask is not None:
            transport.ask = lambda text, questions: ask(server, text, questions)
        return transport

    return make


def _dialling(target, timeout, sock=None):
    """What paramiko is told to reach ``target``, a Target, over ``sock`` if
    there is one."""
    kwargs = {
        "hostname": target.hostname,
        "port": target.port,
        "username": target.user or getpass.getuser(),
        "timeout": timeout,
    }
    if sock is not None:  # (a command may sign in to others before the server answers)
        kwargs.update(sock=sock, banner_timeout=timeout)
    return kwargs


@dataclass
class ConnectionProfile:
    """Stores SSH connection settings."""

    name: str
    host: str
    port: int = 0  # 0: none given (the port in ~/.ssh/config, or 22)
    username: str = ""
    auth_type: str = "key"  # "agent", "key" or "password"
    key_path: str = ""
    last_used: float = 0.0  # when it last connected (time.time()); 0: never
    last_failed: bool = False  # whether its last attempt failed
    password: str = ""  # Note: stored in memory only, not persisted


@dataclass
class RemoteFileInfo:
    """Information about a remote file or directory."""

    name: str
    path: str
    is_dir: bool
    size: int
    mtime: float
    # For a folder: the type of CASA table it holds ("Image", "Measurement
    # Set"...), "" if none, None if not looked at (listed over SFTP)
    table_type: Optional[str] = None


class SSHConnection:
    """
    Manages SSH/SFTP connection to a remote server.

    Usage:
        conn = SSHConnection()
        conn.connect("user@hostname", key_path="~/.ssh/id_rsa")
        conn.download_file("/data/fits/image.fits", "/tmp/cache/image.fits")
        conn.disconnect()
    """

    def __init__(self):
        if not HAS_PARAMIKO:
            raise SSHConnectionError(
                "paramiko is not installed. Install it with: pip install paramiko"
            )

        self._client: Optional[SSHClient] = None
        # The SFTP session for what goes one at a time (looking a file up,
        # a download): for one thread at once. None once a download that
        # failed or was stopped has closed it, until it is next needed.
        self._sftp: Optional[SFTPClient] = None
        self._session = threading.RLock()
        # The sessions the download under way waits on, and whether
        # stop_transfer() has closed them
        self._waited_on: list = []
        self._stopped = False
        self._host: str = ""
        self._port: int = 22
        self._username: str = ""
        self._connected: bool = False
        # The way to a server that is not reached directly: the servers
        # passed through, nearest first, and the commands that are the
        # connection to one of them
        self._gateways: list = []
        self._proxies: list = []
        self._node: str = ""  # the host name that counts instead of the server's (connect_node)
        self._ask: Optional[Callable] = None  # connect()'s
        # Whether a key was enough the last time: one of ~/.ssh is tried
        # before a password is sent, as by ssh
        self.signed_in_by_key: bool = False
        self._last_home: str = ""  # Cached home directory for non-blocking access
        self.last_error: str = ""  # why the last reconnect() failed
        # The error, if the server refused the login of the last reconnect():
        # nothing then connects again by itself (see ensure_connected)
        self.login_refused: Optional[Exception] = None
        # One reconnect() at a time: a health check, the browser's Reconnect
        # and a failed transfer may all try at once, each tearing down the
        # connection the other is making
        self._reconnecting = threading.Lock()
        self._connections_made = 0
        # Files on their way over the connection (see transfer), and when
        # data of one last came or went (time.monotonic())
        self._transfers = 0
        self._counting = threading.Lock()
        self._last_data = 0.0

        # Store connection parameters for auto-reconnect
        self._connect_params: dict = {}

        self._ssh_config: str = self._load_ssh_config()

    @staticmethod
    def _load_ssh_config() -> str:
        """The text of ~/.ssh/config; "" without one."""
        try:
            return read_config()
        except Exception as e:  # (a file paramiko can't read needn't stop us)
            logger.warning(f"[SSH] Ignoring ~/.ssh/config: {e}")
            return ""

    def _resolve_host(self, host, port=None, username=None, hostname=None) -> Target:
        """``host`` as ~/.ssh/config has it; what is given besides counts
        before the config's."""
        try:
            return look_up(self._ssh_config, host, port, username, hostname)
        except Exception as e:  # (a Match paramiko can't run)
            logger.warning(f"[SSH] ~/.ssh/config not used for {host}: {e}")
            return Target(host, hostname or host, port or 22, username or "")

    @staticmethod
    def _new_client():
        """An SSHClient that knows the user's servers: those of
        ~/.ssh/known_hosts and those trusted in SolarViewer. Others are
        confirmed first; a changed key fails, and so does one that was revoked."""
        client = SSHClient()
        known, own = client._system_host_keys, client._host_keys = _HostKeys(), _HostKeys()
        client.load_system_host_keys()
        if KNOWN_HOSTS_FILE.exists():
            client.load_host_keys(str(KNOWN_HOSTS_FILE))
        for keys in (known, own):
            keys.drop(known.revoked)
        client.set_missing_host_key_policy(_AskAboutUnknownHosts(known.revoked))
        return client

    def _way_to(self, target, keys, passphrase, timeout, behind=()):
        """What the connection to ``target`` goes over when ~/.ssh/config
        does not have it reached directly: a socket, or a channel of the last
        gateway. None if it does. ``behind``: what is reached through it."""
        if target.command:
            if not fit_for_a_command(target):
                raise SSHConnectionError(
                    f"The name {target.hostname} is not one to give the ProxyCommand of ~/.ssh/config"
                )
            self._proxies.append(ProxyProcess(target.command))
            return self._proxies[-1].sock
        if not target.jump:
            return None
        behind = (*behind, (target.hostname, target.port))
        gateway = None
        for name, port, user in hops(target.jump):
            hop = self._resolve_host(name, port, user)
            if (hop.hostname, hop.port) in behind:
                raise SSHConnectionError(f"~/.ssh/config has {name} reached through itself")
            # (only the first is reached the way its own entry says)
            sock = (
                self._way_to(hop, keys, passphrase, timeout, behind)
                if gateway is None
                else self._forward(gateway, hop, timeout)
            )
            gateway = hop
            self._open_gateway(hop, sock, keys, passphrase, timeout)
        return self._forward(gateway, target, timeout)

    def _open_gateway(self, hop, sock, keys, passphrase, timeout):
        """Sign in to ``hop``, a server on the way to another, with the SSH
        agent or key files: a password is only for the server itself."""
        client = self._new_client()
        self._gateways.append(client)
        try:
            client.connect(
                **_dialling(hop, timeout, sock),
                key_filename=list(dict.fromkeys([*hop.keys, *keys])),
                passphrase=passphrase or None,
                allow_agent=True,
                look_for_keys=True,
                transport_factory=_transport_for(hop.name, self._ask),
            )
        except Exception as e:
            raise self._failure(e, hop, gateway=hop.name) from e

    def _forward(self, gateway, target, timeout):
        """A channel to ``target`` through the last of the gateways."""
        try:
            return self._gateways[-1].get_transport().open_channel(
                "direct-tcpip", (target.hostname, target.port), ("127.0.0.1", 0), timeout=timeout
            )
        except Exception as e:
            why = getattr(e, "text", "") or e  # (a ChannelException's)
            error = SSHConnectionError(
                f"The gateway {gateway.name} could not reach {target.hostname}:{target.port}: {why}"
            )
            error.gateway = gateway.name
            raise error from e

    def _failure(self, error, target, gateway=""):
        """What to raise for ``error``, met while connecting to ``target``."""
        if isinstance(error, paramiko.BadHostKeyException):
            named = target.hostname if target.port == 22 else f"[{target.hostname}]:{target.port}"
            return _as_connection_error(HostKeyChanged(named), gateway)
        refused = isinstance(error, (paramiko.AuthenticationException, SSHConnectionError))
        if target.command and self._proxies and not refused:
            said = self._proxies[-1].reason()
            if said:
                return SSHConnectionError(f"The ProxyCommand of {target.name} ended: {said}")
        return _as_connection_error(error, gateway)

    def connect(
        self,
        host: str,
        port: int = None,
        username: str = None,
        password: str = None,
        key_path: str = None,
        timeout: float = 30.0,
        passphrase: str = None,
        ask: Callable = None,
    ) -> None:
        """
        Connect to a remote SSH server.

        Args:
            host: Hostname or SSH config alias (can be user@host format)
            port: SSH port (default: 22 or from SSH config)
            username: Username (default: from SSH config or current user)
            password: Password for authentication (optional)
            key_path: Path to private key file (optional, uses SSH agent/default keys if not specified)
            timeout: Connection timeout in seconds
            passphrase: Passphrase of the key file, if it is encrypted
            ask: ask(server, text, [(question, shown), ...]) has the user answer what a
                server asks besides (a code), and returns the answers, or None to give up

        Raises:
            SSHConnectionError: If connection fails
        """
        # Parse user@host format
        if "@" in host:
            parsed_user, host = host.rsplit("@", 1)
            if username is None:
                username = parsed_user

        target = self._resolve_host(host, port, username, self._node or None)
        self._ask = ask
        # (a key only named by ~/.ssh/config may be one the agent holds unlocked)
        keys = target.keys if key_path is None else [os.path.expanduser(key_path)]
        keys = [key for key in keys if os.path.exists(key)]

        try:
            connect_kwargs = _dialling(target, timeout, self._way_to(target, keys, passphrase, timeout))
            connect_kwargs["look_for_keys"] = True

            if password:
                # When password is provided, disable agent to avoid hardware token issues
                connect_kwargs["password"] = password
                connect_kwargs["allow_agent"] = False
            elif keys:
                # When explicit key is provided, disable agent to avoid hardware token issues
                connect_kwargs["key_filename"] = keys[0] if len(keys) == 1 else keys
                if passphrase:
                    connect_kwargs["passphrase"] = passphrase
                connect_kwargs["allow_agent"] = key_path is None
            else:
                # Only use agent when no explicit credentials provided
                connect_kwargs["allow_agent"] = True

            self._client = self._new_client()
            self._client.connect(**connect_kwargs, transport_factory=_transport_for(target.name, ask))

            # Configure keep-alive to prevent connection timeout
            transport = self._client.get_transport()
            if transport:
                transport.set_keepalive(30)  # Send keep-alive every 30 seconds

            # Open SFTP channel. It has no timeout of its own: closing the
            # connection after ``timeout`` ends the wait.
            timed_out = threading.Event()

            def give_up():
                timed_out.set()
                self.abort()

            watchdog = threading.Timer(timeout, give_up)
            watchdog.daemon = True
            watchdog.start()
            try:
                self._sftp = self._client.open_sftp()
            except Exception:
                if timed_out.is_set():
                    raise SSHConnectionError(f"Timed out: no SFTP session after {timeout:.0f} s")
                raise
            finally:
                watchdog.cancel()

            self._host = target.hostname
            self._port = target.port
            self._username = connect_kwargs["username"]
            self.signed_in_by_key = not getattr(transport, "used_password", True)
            self._connected = True
            self._connections_made += 1

            # Store connection parameters for potential reconnect
            self._connect_params = {
                "host": host,
                "port": port,
                "username": username,
                "password": password,
                "key_path": key_path,
                "timeout": timeout,
                "passphrase": passphrase,
            }

        except Exception as e:
            error = self._failure(e, target)
            self._cleanup()
            if error is e:
                raise
            raise error from e

    def _cleanup(self):
        """Clean up connection resources."""
        # The nearest first: closing the SFTP channel of a live connection, or
        # one that goes through a live gateway, sends a message, which waits
        # as long as the network is stalled
        for part in [*self._proxies, *self._gateways]:
            try:
                part.close()
            except Exception:
                pass
        self._proxies, self._gateways = [], []

        if self._client:
            try:
                self._client.close()
            except Exception:
                pass
            self._client = None

        if self._sftp:
            try:
                self._sftp.close()
            except Exception:
                pass
            self._sftp = None

        self._connected = False

    def disconnect(self, clear_credentials: bool = True) -> None:
        """Disconnect from the remote server.

        Args:
            clear_credentials: If True, clear stored connection parameters
        """
        self._cleanup()
        self._host = ""
        self._port = 22
        self._username = ""
        if clear_credentials:
            self._connect_params = {}

    def connect_node(self, node: str):
        """A new connection, made like this one and closed by the caller, to
        ``node``: one of the servers behind this one's name (login nodes), by
        its own."""
        connection = SSHConnection()
        connection._node = node
        connection.connect(**{**self._connect_params, "port": self._port, "username": self._username})
        return connection

    def reconnect(self) -> bool:
        """
        Attempt to reconnect using stored connection parameters.

        Returns:
            True if reconnection succeeded, False otherwise
        """
        if not self._connect_params:
            self.last_error = "No connection to repeat"
            return False

        made = self._connections_made
        with self._reconnecting:
            # Another thread connected again while this one waited
            if self._connections_made != made and self.is_connected():
                return True
            try:
                # Clean up existing connection
                self._cleanup()

                # Reconnect with stored params
                self.connect(**self._connect_params)
                self.last_error, self.login_refused = "", None
                return True
            except SSHConnectionError as e:
                logger.warning(f"[SSH] Reconnection failed: {e}")
                self.last_error = str(e)
                self.login_refused = e if _login_refused(e) else None
                return False
            except Exception as e:
                logger.warning(f"[SSH] Reconnection error: {e}")
                self.last_error = str(e)
                self.login_refused = None
                return False

    @property
    def reconnecting(self) -> bool:
        """Whether a reconnect() is under way (reads waiting for it then
        make no progress, for as long as ``timeout``)."""
        return self._reconnecting.locked()

    def is_connected(self) -> bool:
        """Check if currently connected (passive check only)."""
        if not self._connected or not self._client:
            return False

        # Check if connection is still alive
        try:
            transport = self._client.get_transport()
            if transport is None or not transport.is_active():
                self._connected = False
                return False
            return True
        except Exception:
            self._connected = False
            return False

    def ensure_connected(self) -> bool:
        """
        Ensure connection is active, auto-reconnecting if needed.

        Returns:
            True if connected (possibly after reconnect), False if failed
        """
        if self.is_connected():
            return True

        if self.login_refused:
            # The stored login was refused. Sent again by every health
            # check and every read, it gets an account locked or an
            # address banned (fail2ban) on a shared server: reconnect(),
            # which the user asks for, tries it once more
            self.last_error = str(self.login_refused)
            return False

        # Try to reconnect
        if self._connect_params:
            logger.warning("[SSH] Connection lost, attempting auto-reconnect...")
            if self.reconnect():
                logger.info("[SSH] Auto-reconnect successful")
                return True
            else:
                logger.warning("[SSH] Auto-reconnect failed")

        return False

    @property
    def made(self) -> int:
        """How often it was made: another number after each reconnect()."""
        return self._connections_made

    @property
    def connection_info(self) -> str:
        """The server as the interface names it, "me@server" (with its port
        if that is not 22), also while the connection is lost."""
        return f"{self._username}@{server_name(self)}" if self._host else "Not connected"

    @property
    def host(self) -> str:
        """The server's host name (an ~/.ssh/config alias resolved), or ""."""
        return self._host

    @property
    def username(self) -> str:
        """The user logged in as (kept while the connection is lost), or ""."""
        return self._username

    @property
    def port(self) -> int:
        return self._port

    @property
    def timeout(self) -> float:
        """Seconds a connection attempt waits for the server."""
        return self._connect_params.get("timeout") or 30.0

    @property
    def last_home(self) -> str:
        """The home directory get_home_directory() last found, or ""."""
        return self._last_home

    @property
    def connect_params(self) -> dict:
        """A copy of the parameters connect() was called with."""
        return dict(self._connect_params)

    @property
    def transport(self):
        """The paramiko Transport, or None when not connected."""
        client = self._client  # (another thread may be reconnecting)
        return client.get_transport() if client else None

    def _transports(self) -> list:
        """The Transports of the gateways, nearest first, and of the server:
        closed in this order, none waits for a stalled network."""
        clients = [*self._gateways, self._client]
        found = [client.get_transport() for client in clients if client is not None]
        return [transport for transport in found if transport is not None]

    def exec_command(self, command: str, timeout: float = None):
        """Run ``command`` on the server: (stdin, stdout, stderr), as paramiko's
        SSHClient.exec_command."""
        if not self._client:
            raise SSHConnectionError("Not connected to the server")
        return self._client.exec_command(as_sent(command), timeout=timeout)

    def open_sftp(self):
        """A new SFTP session of its own (e.g. for another thread)."""
        if not self._client:
            raise SSHConnectionError("Not connected to the server")
        return self._client.open_sftp()

    @contextlib.contextmanager
    def transfer(self):
        """Files are fetched or sent over the connection until the block
        ends; it is given the function to call each time data has come or
        gone."""

        def data():
            self._last_data = time.monotonic()

        with self._counting:
            self._transfers += 1
        try:
            yield data
        finally:
            with self._counting:
                self._transfers -= 1

    @property
    def transferring(self) -> bool:
        """Whether files are being fetched or sent, which disconnecting
        would stop."""
        return self._transfers > 0

    def receiving(self, within: float = 10.0) -> bool:
        """Whether a transfer has had data in the last ``within`` seconds: a
        connection that busy is alive, however long a health check's ping
        waits behind its data."""
        return time.monotonic() - self._last_data < within

    def mark_lost(self) -> None:
        """Record that the server stopped answering (seen by a health check),
        and close the connection: whatever waits on it (a listing, a transfer,
        the check itself) then fails at once instead of waiting for the
        server."""
        self._connected = False
        for proxy in list(self._proxies):
            proxy.close()
        for transport in self._transports():
            try:
                transport.close()
            except Exception:
                pass

    def abort(self) -> bool:
        """Close the connection now, from any thread, even while connect()
        is still making it there (which then fails at once). Returns whether
        there was one to close."""
        for proxy in list(self._proxies):
            proxy.close()
        active = [transport for transport in self._transports() if transport.is_active()]
        for transport in active:
            try:
                transport.set_log_channel(_ABORTED_LOG)
                transport.close()
            except Exception:
                pass
        return bool(active)

    def _shared_sftp(self):
        """The connection's own SFTP session (hold ``_session`` to use it)."""
        if self._sftp is None:
            self._sftp = self.open_sftp()
        return self._sftp

    def get_file_info(self, path: str) -> RemoteFileInfo:
        """The file at ``path`` as the server has it now; a folder has the
        date of its newest file (it is taken to be a CASA image: image_date)."""
        if not self.is_connected():
            raise SSHConnectionError("Not connected to the server")

        try:
            with self._session:
                sftp = self._shared_sftp()
                attr = sftp.stat(path)
                is_dir = stat.S_ISDIR(attr.st_mode)
                files = sftp.listdir_attr(path) if is_dir else []
        except FileNotFoundError:
            raise SSHConnectionError(f"{path} is no longer on the server")
        except (EOFError, OSError, paramiko.SSHException) as e:
            if not self.is_connected():
                raise ConnectionLost()
            raise SSHConnectionError(f"{path} could not be looked up on the server: {why_failed(e)}")
        return RemoteFileInfo(
            name=os.path.basename(path),
            path=path,
            is_dir=is_dir,
            size=attr.st_size,
            mtime=image_date(attr.st_mtime, files) if is_dir else attr.st_mtime,
            # ("table.info": it holds a table, of a type not looked at)
            table_type=None if any(f.filename == "table.info" for f in files) else "",
        )

    # ---------- Downloads ----------

    def download_file(
        self,
        remote_path: str,
        local_path: str,
        progress_callback: Optional[Callable[[int, int], None]] = None,
    ) -> str:
        """
        Download a file from the remote server.

        Args:
            remote_path: Path to remote file
            local_path: Path of the local copy
            progress_callback: Optional callback(bytes_transferred,
                total_bytes); it may raise to stop

        Returns:
            ``local_path``
        """

        def fetch(partial, progress):
            self._waiting_on(self._shared_sftp()).get(remote_path, partial, callback=progress)

        return self._download(local_path, progress_callback, fetch)

    def download_directory(
        self,
        remote_path: str,
        local_path: str,
        progress_callback: Optional[Callable[[int, int], None]] = None,
        phase_callback: Optional[Callable[[str], None]] = None,
    ) -> str:
        """
        Download a folder and all it holds (a CASA image).

        Args:
            remote_path: Path to the remote folder
            local_path: Path of the local copy (the folder itself, not the
                one to put it in)
            progress_callback: Optional callback(bytes_transferred,
                total_bytes); it may raise to stop
            phase_callback: Optional callback(text), told what is going on
                while no bytes flow; it may raise to stop

        Returns:
            ``local_path``
        """
        phase = phase_callback or (lambda _text: None)

        def fetch(partial, progress):
            os.makedirs(partial, exist_ok=True)
            # One tar stream from the server where it runs commands (each
            # file over SFTP costs several round trips), else file by file
            phase("Sizing the folder…")
            if not self._download_by_tar(remote_path, partial, progress):
                files = self._get_files_recursive_with_sizes(remote_path, phase=phase)
                self._download_files(files, partial, progress)

        return self._download(local_path, progress_callback, fetch)

    def _download(self, local_path, progress_callback, fetch):
        """One download at a time: ``fetch(path, progress)`` into a path
        beside ``local_path``, which it is moved to once whole. One that
        fails or is stopped leaves nothing, and what was there before."""
        if not self.is_connected():
            raise SSHConnectionError("Not connected to the server")
        os.makedirs(os.path.dirname(local_path), exist_ok=True)
        partial = partial_path(local_path)
        with self._session, self.transfer() as data:  # (one stopped just before this ends first)

            def progress(transferred, total):
                data()
                if progress_callback is not None:
                    progress_callback(transferred, total)

            self._waited_on, self._stopped = [], False
            try:
                fetch(partial, progress)
                put_in_place(partial, local_path)
                return local_path
            except Exception as e:
                discard(partial)
                if self._stopped or isinstance(e, InterruptedError):
                    self._recover_after_transfer_failure(is_network_error=False)
                    raise InterruptedError("Download cancelled")
                network = (socket.timeout, EOFError, ConnectionResetError, BrokenPipeError)
                if isinstance(e, network) or not self.is_connected():
                    # Network-level failures — transport is likely dead
                    self._recover_after_transfer_failure(is_network_error=True)
                    raise ConnectionLost()
                # Other failures (permission, disk, etc.) — SFTP channel may be bad
                self._recover_after_transfer_failure(is_network_error=False)
                failed = SSHConnectionError(getattr(e, "strerror", None) or str(e) or type(e).__name__)  # (why_failed goes by its number)
                # (by which a full disk of this computer is known, and a file here from one there)
                failed.errno, failed.filename = getattr(e, "errno", None), getattr(e, "filename", None)
                raise failed
            finally:
                self._waited_on = []

    def _waiting_on(self, channel):
        """``channel`` (an SFTP session or a command's channel), which the
        download under way is about to wait on."""
        self._waited_on.append(channel)
        if self._stopped:
            raise InterruptedError("Download cancelled")
        return channel

    def stop_transfer(self) -> None:
        """End the download under way at once, from any thread. (It would
        see a flag only when data next arrives, on a stalled link never.)"""
        self._stopped = True
        for channel in list(self._waited_on):
            close_later(channel)

    def _recover_after_transfer_failure(self, is_network_error: bool = False):
        """Recover the SFTP channel after a failed transfer.

        If is_network_error is True, the transport is likely dead and we
        attempt a full SSH reconnection.  Otherwise only the SFTP channel is
        closed, and opened again when next needed: what the server still
        sends for this transfer is not taken for the answer to the next.
        """
        if is_network_error:
            # Transport is probably dead — try full reconnect (which replaces
            # the SFTP channel; another thread's reconnect may have already)
            logger.warning("[SSH] Network error during transfer, attempting full reconnect...")
            try:
                if self.reconnect():
                    logger.warning("[SSH] Reconnect successful after transfer failure")
                else:
                    logger.warning("[SSH] Reconnect failed after transfer failure")
            except Exception as e:
                logger.warning(f"[SSH] Reconnect error: {e}")
        elif self._sftp is not None:
            close_later(self._sftp)
            self._sftp = None

    def _download_by_tar(self, remote_path, local_path, progress_callback):
        """Fetch folder ``remote_path`` into the folder ``local_path`` as one
        tar stream from a command on the server: on ui-02 a CASA image (9
        files) took 2.6 s so against 10.6 s over SFTP, whose every file waits
        on several round trips. Returns False, to fetch it over SFTP instead,
        where the server runs no commands, has no tar or the stream fails."""
        import shlex
        import tarfile

        if not hasattr(tarfile, "data_filter"):
            return False  # (a Python without tar's safe extraction)
        # The files' total size first (for the progress; not du: some file
        # systems give folders the size of their contents), then the tar.
        # (Links are followed, as over SFTP: what they lead to is not here.)
        command = (
            f"cd {shlex.quote(remote_path)} && "
            "find -L . -type f -printf '%s\\n' | awk '{s += $1} END {printf \"%.0f\\n\", s}' && "
            "tar chf - ."
        )
        try:
            _, stdout, _ = self.exec_command(command)
        except Exception:
            return False
        channel = self._waiting_on(stdout.channel)
        try:
            line = stdout.readline().strip()
            if not line.isdigit():
                return False
            reader = _CountingReader(stdout, int(line), progress_callback)
            try:
                with tarfile.open(fileobj=reader, mode="r|") as tar:
                    for member in tar:
                        tar.extract(member, local_path, filter="data")
            except tarfile.TarError:
                return False
            if channel.recv_exit_status() != 0:
                return False  # (a file tar could not read: SFTP says which)
            reader.finish()
            return True
        finally:
            close_later(channel)

    def _download_files(self, files, local_dir, progress_callback):
        """Fetch ``files`` ((remote, relative path, size)) into ``local_dir``,
        several at a time: each SFTP channel has its own sftp-server, which
        reads the disk one request at a time, so a folder of small files (a
        CASA image) spends most of its time waiting on round trips. The
        largest go first; the extra channels open meanwhile (slow on some
        servers) and join when ready."""
        total_bytes = sum(size for _, _, size in files)
        queue = sorted(files, key=lambda f: -f[2])
        state = threading.Condition()
        fetched = [0]  # bytes, all files
        fetching = [0]  # files being fetched
        failed = []

        def take():
            with state:
                if failed or not queue:
                    return None
                fetching[0] += 1
                return queue.pop(0)

        def work(sftp):
            while True:
                item = take()
                if item is None:
                    return
                remote_file, rel_path, file_size = item
                local_file = os.path.join(local_dir, rel_path)
                last = [0]

                def file_progress(transferred, _):
                    with state:
                        fetched[0] += transferred - last[0]
                        last[0] = transferred
                        current = fetched[0]
                    progress_callback(current, total_bytes)

                try:
                    os.makedirs(os.path.dirname(local_file), exist_ok=True)
                    sftp.get(remote_file, local_file, callback=file_progress)
                    file_progress(file_size, file_size)  # (an empty file too)
                except BaseException as e:
                    with state:
                        failed.append(e)
                finally:
                    with state:
                        fetching[0] -= 1
                        state.notify_all()

        def helper():
            try:
                sftp = self.open_sftp()
            except Exception:
                return  # (the other channels carry on)
            try:
                work(self._waiting_on(sftp))
            except InterruptedError:
                pass
            finally:
                close_later(sftp)

        for _ in range(min(DOWNLOAD_CHANNELS, len(files)) - 1):
            threading.Thread(target=helper, name="sftp-folder", daemon=True).start()
        work(self._waiting_on(self._shared_sftp()))
        # The files other channels are still fetching (not a channel still
        # opening: it finds nothing left and closes)
        with state:
            state.wait_for(lambda: fetching[0] == 0)
            if failed:
                raise failed[0]

    def _get_files_recursive_with_sizes(
        self, remote_path: str, base_path: str = None, phase=None
    ) -> List[Tuple[str, str, int]]:
        """Get all files in a folder recursively with their sizes."""
        if base_path is None:
            base_path = remote_path
        if phase is not None:
            phase("Listing the folder's files…")

        files = []
        for attr in self._waiting_on(self._shared_sftp()).listdir_attr(remote_path):
            full_path = os.path.join(remote_path, plain_name(attr.filename))
            rel_path = os.path.relpath(full_path, base_path)

            if stat.S_ISDIR(attr.st_mode):
                files.extend(self._get_files_recursive_with_sizes(full_path, base_path, phase))
            else:
                files.append((full_path, rel_path, attr.st_size))

        return files

    def get_home_directory(self) -> str:
        """Get the home folder on the remote server."""
        if not self.is_connected():
            raise SSHConnectionError("Not connected to the server")

        try:
            # Use SFTP normalize to get absolute path of ~
            # Note: this returns the canonical/resolved path, not the symlinked path
            # e.g. if /home/user is a symlink to /misc/home/user, this returns /misc/home/user
            with self._session:
                home = self._shared_sftp().normalize(".")
            # Cache for non-blocking access later
            self._last_home = home
            return home
        except Exception:
            return "/"
