"""
What one command on the server says of many files at once: the names in several
folders, how many there are in many, and the headers of many images. By SFTP each
folder and each header is a handful of trips to the server, which on a slow connection
makes minutes of the few hundred images of an observation.

It takes a server that runs commands, with ``find`` for the names and ``python3``
for the headers. What does not come this way is for the caller to ask by SFTP
(remote_files.RemoteFiles).
"""

import logging
import math
import os
import shlex
import socket
import struct
import time
import weakref
import zlib
from contextlib import closing

import paramiko

from .ssh_manager import SSHConnectionError

logger = logging.getLogger(__name__)

SAID_WITHIN = 30  # s: a command that says nothing for so long is given up...
AGAIN_AFTER = 600  # s: ...and that server is not given another before this
LONGEST = 60_000  # bytes of names in one command, less than any server takes
# What ends a command early, or an answer that is none
FAILURES = SSHConnectionError, paramiko.SSHException, EOFError, OSError, zlib.error

# Both go to the server as one line: csh ends a text in quotes at a line break, and
# takes what follows for commands.
#
# For sh: of each of the folders given to it a "/" and then of all that is in it its type
# ("l": a link) and that of what it leads to ("d": a folder), when it was changed, its
# size and its name; after the last of all "//". A zero byte ends each, and whatever a
# login says before.
_NAMES = (
    r"""printf '\0'; for folder do printf '/\0'; """
    r"""find "$folder/" -mindepth 1 -maxdepth 1 -printf '%y%Y%T@ %s %f\0' || exit 1; done; printf '//\0'"""
)
_END = b"\0//\0"

# For sh: a line for each of the folders given to it that can be read, with how many images, dynamic
# spectra, folders and other files there are in it, those whose names begin with a dot left out; or
# with how many bytes there are in all its files. The line ends in the number of the folder,
# from 1. Nothing where find has no -printf, as BusyBox and macOS. (awk's own words have no
# quote in them, and no "!": the C shell reads that between quotes, too.)
_ABLE = "find / -maxdepth 0 -printf x >/dev/null 2>&1"
_EACH = r"""n=0; for folder do n=$((n + 1));
 test -r "$folder" && test -x "$folder" && printf '= %s %s\n' "$n" "$folder"; done;"""
_NUMBER = r"""/^= / { sub(/^= /, ""); n = $1; sub(/^[0-9]+ /, ""); number[$0] = n; next }"""
_COUNTS = r"""find -H "$@" -mindepth 1 -maxdepth 1 -not -name '.*' -printf '%Y %H/%f\n' 2>/dev/null;"""
_COUNTED = r"""
 match($0, /\/[^\/]*$/) {
 folder = substr($0, 3, RSTART - 3); name = tolower(substr($0, RSTART + 1));
 if (name ~ (/^d/ ? "[.](image|im)$|[.]image[.]" : "[.](fits|fts|fit)([.](gz|fz))?$")) {
 if (name ~ (/^d/ ? "^$" : "dyn_?spec|dspec|spectr")) spectra[folder]++; else images[folder]++ }
 else if (/^d/) folders[folder]++; else files[folder]++ }
 END { for (one in number)
 printf "= %d %d %d %d %d\n", images[one], spectra[one], folders[one], files[one], number[one] }"""
_BYTES = r"""find -H "$@" -type f -printf '%s %H\n' 2>/dev/null;"""
_ADDED = r"""
 /^[0-9]+ / { size = $1; sub(/^[0-9]+ /, ""); bytes[$0] += size }
 END { for (one in number) printf "= %.0f %d\n", bytes[one], number[one] }"""

# For python3 (3.4 will do): after a word that no login says, packed, of each of the files
# given to it when it was changed, how long it is and how long the blocks of its header
# are, and these: with those of the next header, if the first has no image. Nothing of a
# file that cannot be read, or has no end of its header in the first 3 MB.
_MARK = b"\0headers:"
_ENTRY = ">qqI"
_HEADERS = rf"""
import gzip, os, struct, sys, zlib
from concurrent.futures import ThreadPoolExecutor

def header(f):
    said = b''
    for _ in range(1000):
        block = f.read(2880)
        said += block
        cards = [block[at:at + 80].rstrip() for at in range(0, 2880, 80)]
        if len(block) == 2880 and b'END' in cards:
            return said
        if len(block) < 2880:
            break
    raise ValueError('no end')

def no_image(said):
    cards = [said[at:at + 80] for at in range(0, len(said), 80)]
    return any(card[:9] == b'NAXIS   =' and card[9:].split(b'/')[0].strip() == b'0' for card in cards)

def entry(path):
    try:
        seen = os.stat(path)
        with (gzip.open if path.lower().endswith('.gz') else open)(path, 'rb') as f:
            said = header(f)
            if no_image(said):
                said += header(f)
    except Exception:
        return struct.pack('{_ENTRY}', 0, 0, 0)
    return struct.pack('{_ENTRY}', int(seen.st_mtime), seen.st_size, len(said)) + said

out = getattr(sys.stdout, 'buffer', sys.stdout)
out.write(bytes(1) + {_MARK[1:]!r})
pack = zlib.compressobj()
for said in ThreadPoolExecutor(8).map(entry, sys.argv[1:]):
    out.write(pack.compress(said) + pack.flush(zlib.Z_SYNC_FLUSH))
    out.flush()
"""


_silent = weakref.WeakKeyDictionary()  # a connection -> when a command said nothing there


def _is_silent(connection):
    return time.monotonic() - _silent.get(connection, -math.inf) < AGAIN_AFTER


def _given_up(connection, error):
    if isinstance(error, socket.timeout):
        _silent[connection] = time.monotonic()


def names(connection, folders):
    """[[(name, whether it is a folder, (when it was changed (s), its size), or None
    for a link)]] of what is in each of the ``folders`` of the server. None if that
    is not known in the end: there are no commands there, no such find, a folder
    that cannot be read."""
    if _is_silent(connection):
        return None
    try:
        _, stdout, _ = connection.exec_command(_command(["sh", "-c", _NAMES, "sh"], folders), timeout=SAID_WITHIN)
        with closing(stdout.channel) as channel:  # (here, not on the thread that would collect it)
            said, data = bytearray(), b""
            # (not to the end of the output: what a login has started can hold that open)
            while said.find(_END, -len(data) - len(_END)) < 0:
                data = channel.recv(1 << 16)
                if not data:
                    return None
                said += data
    except FAILURES as e:
        logger.debug(f"The folders are not listed by a command: {e}")
        _given_up(connection, e)
        return None
    said, listed = bytes(said).split(b"\0"), []
    for word in said[said.index(b"/") : said.index(b"//")]:
        if word == b"/":
            listed.append([])
            continue
        try:
            changed, size, name = word[2:].split(b" ", 2)
            seen = None if word[:1] == b"l" else (int(changed.split(b".")[0]), int(size))
            listed[-1].append((name.decode(), word[1:2] == b"d", seen))
        except ValueError:
            pass  # (no text: SFTP has that alone, too)
    return listed


def counts(connection, folders):
    """{folder: (how many images there are in it, dynamic spectra, folders, other files)}, by
    their names, of those of the ``folders`` of the server that can be read."""
    return _said_of_each(connection, _COUNTS, _COUNTED, folders, 4)


def sizes(connection, folders):
    """{folder: how many bytes all that is in it has} of the ``folders`` of the server:
    those of CASA images."""
    return {folder: size for folder, (size,) in _said_of_each(connection, _BYTES, _ADDED, folders, 1).items()}


def _said_of_each(connection, asked, added, folders, many):
    """{folder: ``many`` numbers} as the lines say that the ``added``, awk, makes of what
    the ``asked``, sh, says of the ``folders``. {} where the server does not say it."""
    script = f"{_ABLE} && {{ {_EACH} {asked} }} | awk '{_NUMBER} {added}'; echo =".replace("\n", "")
    said = {}
    for part in _parts(folders) if not _is_silent(connection) else ():
        try:
            _, stdout, _ = connection.exec_command(_command(["sh", "-c", script, "sh"], part), timeout=SAID_WITHIN)
            with closing(stdout.channel) as channel:
                lines = bytearray()
                while not (lines == b"=\n" or lines.endswith(b"\n=\n")):  # (as for the names)
                    data = channel.recv(1 << 16)
                    if not data:
                        break
                    lines += data
        except FAILURES as e:  # (which is no word on how fast the rest is)
            logger.debug(f"What is in the folders is not counted: {e}")
            break
        for line in lines.decode(errors="replace").split("\n"):
            mark, *numbers = line.split(" ")
            if mark == "=" and len(numbers) == many + 1 and all(number.isdigit() for number in numbers):
                said[part[int(numbers[-1]) - 1]] = tuple(map(int, numbers[:-1]))
    return said


def headers(connection, paths, cancelled=None):
    """Of each of the FITS files ``paths`` of the server, as they come: (path, when
    it was changed (s), its size, the blocks of its header; none if it could not be
    read). Ends early once ``cancelled()``, and where the server does not go on."""
    for part in _parts(paths) if not _is_silent(connection) else ():
        try:
            yield from _headers_of(connection, part, cancelled)
        except FAILURES as e:
            logger.debug(f"The headers do not come by a command: {e}")
            _given_up(connection, e)
            return
        if cancelled is not None and cancelled():
            return


def _parts(paths):
    """The ``paths`` in as many lists as it takes commands to name them all."""
    part, length = [], 0
    for path in paths:
        more = len(os.fsencode(shlex.quote(path))) + 1
        if part and length + more > LONGEST:
            yield part
            part, length = [], 0
        part.append(path)
        length += more
    if part:
        yield part


def _headers_of(connection, paths, cancelled):
    # (-I: without it a queue.py of the user's own in their home folder is run in
    # the place of Python's)
    command = _command(["python3", "-I", "-c", f"exec({_HEADERS!r})"], paths)
    _, stdout, _ = connection.exec_command(command, timeout=SAID_WITHIN)
    with closing(stdout.channel):
        stdout.channel.settimeout(0.5)  # (then it asks whether that is cancelled)
        said = _Said(stdout.channel, cancelled)
        for path in paths:
            entry = said.take(struct.calcsize(_ENTRY))
            if entry is None:
                return
            changed, size, length = struct.unpack(_ENTRY, entry)
            blocks = said.take(length)
            if blocks is None:
                return
            yield path, changed, size, blocks


class _Said:
    """What a command says over ``channel`` after the mark, unpacked."""

    def __init__(self, channel, cancelled):
        self._channel, self._cancelled = channel, cancelled or (lambda: False)
        self._unpack, self._there, self._before = zlib.decompressobj(), b"", b""

    def take(self, count):
        """Its next ``count`` bytes, None once cancelled. Raises EOFError if it has
        ended before."""
        while len(self._there) < count:
            data = self._received()
            if data is None:
                return None
            if not data:
                raise EOFError("it ended early")
            if self._before is not None:  # (what a login says)
                before, mark, data = (self._before + data).partition(_MARK)
                self._before = None if mark else before
                if not mark:
                    continue
            self._there += self._unpack.decompress(data)
        taken, self._there = self._there[:count], self._there[count:]
        return taken

    def _received(self):
        began = time.monotonic()
        while not self._cancelled():
            try:
                return self._channel.recv(1 << 16)
            except socket.timeout:
                if time.monotonic() - began > SAID_WITHIN:
                    raise
        return None


def _command(start, words):
    return " ".join(map(shlex.quote, [*start, *words]))
