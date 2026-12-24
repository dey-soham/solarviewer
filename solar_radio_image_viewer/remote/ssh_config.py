"""
What ~/.ssh/config says of a server: its own name, port, user and keys, and
the way to it when it is not reached directly: through other servers
(ProxyJump) or through a command that is the connection (ProxyCommand).
"""

import glob
import logging
import os
import re
import shlex
import signal
import socket
import subprocess
import tempfile
import threading
from dataclasses import dataclass, field
from pathlib import Path

try:
    from paramiko.config import SSHConfig
except ImportError:  # (nothing connects without paramiko)
    SSHConfig = None

logger = logging.getLogger(__name__)

_INCLUDE = re.compile(r"^\s*include(?:\s*=\s*|\s+)(.+)$", re.IGNORECASE)
_BLOCK = re.compile(r"^\s*(?:host|match)\b", re.IGNORECASE)
_INCLUDES_WITHIN = 16  # files that include files, as deep as ssh goes

# [user@]host[:port], one of the servers of a ProxyJump
_HOP = re.compile(
    r"^(?:ssh://)?(?:(?P<user>.+)@)?(?P<host>\[[^\]]+\]|[^:@]+)(?::(?P<port>\d+))?/?$"
)


@dataclass
class Target:
    """A server to connect to, as ~/.ssh/config has it."""

    name: str  # as it was asked for (an alias)
    hostname: str
    port: int = 22
    user: str = ""  # "": neither asked for nor in the file
    keys: list = field(default_factory=list)  # its key files, those that exist
    jump: str = ""  # ProxyJump: "[user@]host[:port],…"
    command: str = ""  # ProxyCommand


def config_path():
    return Path.home() / ".ssh" / "config"


def read_config():
    """The text of ~/.ssh/config, "" without one, the files it includes in
    their places (paramiko passes over Include). OSError or ValueError if it
    cannot be read."""
    path = config_path()
    if not path.exists():
        return ""
    text = "\n".join(_lines(path)) + "\n"
    SSHConfig.from_text(text)  # (raises what is wrong with it)
    return text


def _lines(path, within=0):
    block = "Host *"  # what the lines after an Include belong to
    for line in path.read_text(encoding="utf-8").splitlines():
        if _BLOCK.match(line):
            block = line
        included = _INCLUDE.match(line)
        if included is None:
            yield line
        elif within < _INCLUDES_WITHIN:
            for pattern in shlex.split(included.group(1)):
                pattern = os.path.join(config_path().parent, os.path.expanduser(pattern))
                for name in sorted(glob.glob(pattern)):
                    try:
                        yield from list(_lines(Path(name), within + 1))
                    except (OSError, ValueError) as e:
                        logger.warning(f"[SSH] Ignoring {name}: {e}")
            yield block


def host_names(text):
    """The servers named in a config's ``text``, in alphabetical order (its
    patterns are for others)."""
    names = SSHConfig.from_text(text).get_hostnames()
    return sorted((n for n in names if not re.search(r"[*?!]", n)), key=str.lower)


def look_up(text, name, port=None, user=None, hostname=None):
    """The Target that ``name`` is for a config's ``text``; the others, if
    given, count before the config's, as for ssh. Raises what paramiko does for
    a Match it cannot evaluate."""
    given = (("Port", port), ("User", user), ("HostName", hostname))
    given = "".join(f"  {key} {value}\n" for key, value in given if value)
    # (the first value of each counts, also for %p and %r in the others)
    config = SSHConfig.from_text(f"Host *\n{given}{text}").lookup(name)
    target = Target(name, config["hostname"], user=config.get("user") or "")
    if "port" in config:
        try:
            target.port = int(config["port"])
        except ValueError:
            logger.warning(f"[SSH] Ignoring the port of {name} in ~/.ssh/config: {config['port']}")
    keys = [os.path.expanduser(key) for key in config.get("identityfile", ())]
    target.keys = [key for key in keys if os.path.exists(key)]
    # Of the two, the one that comes first counts; "none" is directly
    way = next((key for key in config if key in ("proxyjump", "proxycommand")), None)
    value = (config[way] if way else None) or ""
    if value and value.lower() != "none":
        if way == "proxyjump":
            target.jump = value
        else:
            target.command = value
    return target


def hops(jump):
    """The servers of a ProxyJump, nearest first, as (name, port or None,
    user or None). ValueError if it is not one."""
    found = []
    for text in jump.split(","):
        match = _HOP.match(text.strip())
        if match is None:
            raise ValueError(f"the ProxyJump {jump} of ~/.ssh/config is not a list of servers")
        port = match.group("port")
        found.append((match.group("host").strip("[]"), int(port) if port else None, match.group("user")))
    return found


def fit_for_a_command(target):
    """Whether the server's and user's names can stand in the ProxyCommand:
    a shell reads it, and a pasted name may hold anything."""
    names = [target.name, target.hostname] + ([target.user] if target.user else [])
    return all(re.fullmatch(r"(?!-)[\w.:%+@\[\]-]+", name) for name in names)


class ProxyProcess:
    """A ProxyCommand under way. Its input and output are the connection to
    the server, which paramiko has the other end of (``sock``). (paramiko's own
    ProxyCommand goes on reading when the command has ended, and does not say
    why it did.)"""

    def __init__(self, command):
        self._closing = False
        self._said = tempfile.TemporaryFile()
        self.sock, end = socket.socketpair()
        try:
            self._process = subprocess.Popen(
                [os.environ.get("SHELL") or "/bin/sh", "-c", "exec " + command],
                stdin=end, stdout=end, stderr=self._said,
                start_new_session=True,  # (no terminal: it cannot wait for an answer there)
            )
        except OSError:
            self.sock.close()
            self._said.close()
            raise
        finally:
            end.close()

    def reason(self):
        """Why it ended by itself, in its own words (the last line), or ""."""
        try:
            self._process.wait(1.0)  # (its end is closed a moment before)
        except subprocess.TimeoutExpired:
            return ""
        try:
            self._said.seek(0)
            lines = self._said.read().decode(errors="replace").splitlines()
        except ValueError:  # (closed meanwhile)
            return ""
        return next((line.strip() for line in reversed(lines) if line.strip()), "")

    def close(self):
        """End it, not waiting."""
        if self._closing:
            return
        self._closing = True
        self.sock.close()
        threading.Thread(target=self._end, name="ssh-proxy-end", daemon=True).start()

    def _end(self):
        for how in (signal.SIGTERM, signal.SIGKILL):
            if self._process.poll() is not None:
                break
            try:
                os.killpg(self._process.pid, how)
                self._process.wait(2.0)
            except (OSError, subprocess.TimeoutExpired):
                pass
        self._said.close()
