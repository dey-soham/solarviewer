"""
Why something failed, in the words that users are told: the same words for the same
fault, wherever it is met.

``why_failed(error)`` gives them as the end of a sentence, without its full stop, to go
behind what did not work: "sun.fits could not be opened: you have no permission to
read it". ``sentence`` makes a sentence of its own of them, ``capital`` a note that
stands alone, and ``clause`` the end of a sentence of one of these.

What the program raises itself, to say something, is told in its own words, and so is
what a library says. The system's words are for programmers ("[Errno 13] Permission
denied: '/data/sun.fits'"): the numbers that go with them say what they mean.
"""

import errno
import os
import re
import sys

NO_ROOM = errno.ENOSPC, errno.EDQUOT, errno.EFBIG
NOT_ALLOWED = errno.EACCES, errno.EPERM, errno.EROFS

FULL = "the disk is full"
GONE = "it is not there any more"
NO_READING = "you have no permission to read it"
NO_WRITING = "files cannot be written in this folder"
NO_FOLDER = "its folder is not there"
NO_MEMORY = "there is not enough memory for it"
NO_ANSWER = "no answer in time"
BROKE_OFF = "the connection broke off"
OFFLINE = "this computer seems to be offline"
NO_CONNECTIONS = "it takes no connections"
NO_WAY = "it cannot be reached from this network"
NOT_SECURE = "there is no secure connection to it"
# Those of the way to a server
OF_THE_WAY = OFFLINE, NO_ANSWER, BROKE_OFF, NO_CONNECTIONS, NO_WAY, NOT_SECURE
# These say all there is to say: the details of the error tell nobody more
_ENOUGH = re.compile("|".join((
    GONE[2:], NO_READING[:-2], NO_WRITING, NO_FOLDER, FULL, *OF_THE_WAY,
    "file is (still being written|cut short|empty|a web page)", "not a FITS file",  # (processing/fits_io.py: what_is_wrong)
)))

_BY_NUMBER = {
    errno.ENOENT: GONE,
    errno.ENOTDIR: GONE,
    errno.EISDIR: "it is a folder",
    errno.EEXIST: "it is there already",
    errno.EBUSY: "another program is using it",
    errno.EMFILE: "too many files are open",
    errno.ENFILE: "too many files are open",
    errno.ENAMETOOLONG: "its name is too long",
    errno.ENOMEM: NO_MEMORY,
    errno.EIO: "the disk it is on has a fault",
    errno.ESTALE: "the disk it is on is gone",
    errno.ENODEV: "the disk it is on is gone",
    errno.ENOTCONN: "the disk it is on is gone",  # (one of another computer)
    errno.EPIPE: "the program that writes it has ended",
    errno.ECONNRESET: BROKE_OFF,
    errno.ECONNABORTED: BROKE_OFF,
    errno.ECONNREFUSED: NO_CONNECTIONS,
    errno.ETIMEDOUT: NO_ANSWER,
    errno.EHOSTUNREACH: NO_WAY,
    errno.ENETUNREACH: OFFLINE,
    errno.ENETDOWN: OFFLINE,
}
# What stands where a file, or its folder, was to be made
_NAME_TAKEN = {
    errno.ENOTDIR: "there is a file with the name of its folder",
    errno.EISDIR: "there is a folder with this name",
}
# What libraries make of the same faults, which leave out the number
_IN_WORDS = (
    (r"No space left on device|Not enough space on disk|Disk quota exceeded|^\d+ requested and \d+ written$", FULL),  # (numpy's, the last)
    ("^Permission denied|^RegularFileIO: .*Permission denied", NO_READING),  # (the second is casacore's)
    ("^No such file or directory", GONE),
    ("^timed out$", NO_ANSWER),
    ("Name or service not known|name resolution|nodename nor servname|getaddrinfo failed|^Network is unreachable", OFFLINE),
    ("^Connection refused|^Unable to connect to port", NO_CONNECTIONS),
    ("^No route to host", NO_WAY),
    ("Error reading SSH protocol banner", "what answers there is not an SSH server"),
    ("^No online VSO mirrors", "none of its servers answers"),  # (sunpy's)
    ("^Table .* does not exist", "it is not a CASA table, or a damaged one"),  # (casacore's, of a folder that is there)
    ("^Failure$", "the server gives no reason"),  # (paramiko's, of a server that says no more)
    ("encoded as UTF-8|surrogates not allowed", "its name has letters that are not valid: give it another name"),
)
# Those that begin a sentence and have no capital in the middle of one (names keep theirs)
_WORDS = re.compile(
    r"(A|All|An|Another|Any|Both|Cannot|Choose|Could|Each|Every|Files?|From|How|In|It|Its|Less|More|None|No|Not|Nothing|One|"
    r"Only|Several|Some|That|The|Their|There|These|This|Those|Too|Two|What|When|Where|Which|With|Without|You|Your)\b"
)


_PACKAGES = {"casacore": "python-casacore", "PIL": "Pillow"}  # modules whose package has another name


def install_hint(missing, platform=None) -> str:
    """The commands that install the ``missing`` modules here, one to a line.
    python-casacore has no wheels for macOS: pip would compile it there,
    which needs the casacore C++ libraries, so on a Mac it is taken from
    conda-forge, which has it built."""
    names = [package_of(module) for module in missing]
    lines = []
    if (platform or sys.platform) == "darwin" and "python-casacore" in names:
        names.remove("python-casacore")
        lines.append("conda install -c conda-forge python-casacore")
    if names:
        lines.append("pip install " + " ".join(names))
    return "\n".join(lines)


def package_of(module):
    """The package that brings the ``module``."""
    return _PACKAGES.get(module, module)


def not_installed(module):
    """What is said, as the end of a sentence, of a ``module`` that is missing."""
    return f"the Python package {package_of(module)} is not installed. To install it: {install_hint([module])}"


def clause(text):
    """``text``, a sentence, as the end of one: with no capital and no full stop."""
    text = text.strip().rstrip(".")
    return text[:1].lower() + text[1:] if _WORDS.match(text) else text


def capital(text):
    """``text``, the end of a sentence, as a note of its own, with a capital. (A name
    keeps its small letter: that of a file, say.)"""
    text = text.strip()
    return text[:1].upper() + text[1:] if re.match(r"[a-z]+( |,|$)", text) else text


def sentence(text):
    """``text``, the end of a sentence, as one of its own."""
    return ended(capital(text))


def cannot_be_read(path):
    """GONE or NO_READING if that is how it stands with the file ``path``, else ""."""
    try:
        os.stat(path)
    except PermissionError:  # (its folder is closed)
        return NO_READING
    except OSError:
        return GONE
    return "" if os.access(path, os.R_OK) else NO_READING


def lost(path, name):
    """Why the file ``path``, from which an image on the screen was read (and which has the
    ``name`` there), cannot be read again, as the end of a sentence; "" if it can."""
    why = cannot_be_read(path)
    if why == GONE:
        return f"{name} is not there any more. It was moved or deleted after it was opened"
    return why and f"you have no permission to read {name}"


def says_enough(text):
    """Whether nobody needs the details of a fault of which ``text`` is said: a file that
    is gone, say."""
    return bool(_ENOUGH.search(text))


def because(what, why=""):
    """``what`` did not work ("The curve could not be fetched"), and ``why``, the end of
    a sentence: the two as one sentence, or as two where the reason has a colon of its
    own ("Helioviewer could not be reached: this computer seems to be offline")."""
    if ": " in why.split(". ")[0]:
        return f"{what}. {capital(why)}"
    return f"{what}: {why}" if why else what


# A text that ends in what is typed in a terminal
_TO_TYPE = re.compile(r":\n[^\n]+(?:\n[^\n]+)*$|: (?:pip|conda) install [^\n]+$")


def ended(text):
    """``text`` with a full stop, unless it has an end, or ends in a command (which
    would be copied with it)."""
    return text if not text or text.endswith((".", "…", "?")) or _TO_TYPE.search(text) else f"{text}."


def together(*sentences):
    """The ``sentences`` one after the other; what follows a command is on a line of its own."""
    text = ""
    for sentence in filter(None, sentences):
        text += ("\n" if _TO_TYPE.search(text) else " " * bool(text)) + sentence
    return text


def in_plain_words(said):
    """What a library ``said`` in the words of this module, "" if it is none of them."""
    return next((words for theirs, words in _IN_WORDS if re.search(theirs, said)), "")


def _was_written(path):
    """Whether what an error names, ``path``, was being written: it can be read, or is
    not there yet."""
    if os.access(path, os.R_OK):
        return True
    return os.access(os.path.dirname(path) or ".", os.R_OK | os.X_OK) and not os.path.lexists(path)


def why_failed(error, writing=None):
    """Why ``error`` was raised, as the end of a sentence. ``writing`` a file, not
    reading one, is what failed (None: as the file that the error names tells)."""
    number, path = getattr(error, "errno", None), getattr(error, "filename", None)
    if type(error).__module__ == "ssl":  # (it has numbers of its own)
        return BROKE_OFF if "EOF" in str(error) else NOT_SECURE
    if type(error).__module__.split(".")[0] in ("requests", "urllib3") or type(error).__name__ in ("HTTPError", "URLError"):
        from .network import plain_reason  # (which looks for the connection's own error in them)

        return plain_reason(error)
    if number in NO_ROOM:
        return FULL
    if number in NOT_ALLOWED:
        if writing is None:
            writing = isinstance(path, str) and _was_written(path)
        return NO_WRITING if writing else NO_READING
    if number == errno.ENOENT and (writing or isinstance(path, str) and not os.path.isdir(os.path.dirname(path) or ".")):
        return NO_FOLDER
    if writing and number in _NAME_TAKEN:
        return _NAME_TAKEN[number]
    if number in _BY_NUMBER:
        return _BY_NUMBER[number]
    if isinstance(error, MemoryError):
        return NO_MEMORY
    if isinstance(error, TimeoutError):
        return NO_ANSWER
    if isinstance(error, EOFError) and not str(error):  # (paramiko's; a file that ends too early has words)
        return BROKE_OFF
    if isinstance(error, UnicodeDecodeError):
        return "it is not text"
    if isinstance(error, ModuleNotFoundError) and error.name:
        return not_installed(error.name.split(".")[0])
    said = (getattr(error, "strerror", None) or str(error)).strip()
    return in_its_words(error, said.splitlines()[0] if said else "", writing)


def in_its_words(error, said, writing=False):
    """Why ``error`` was raised, by what it ``said``, as the end of a sentence."""
    said = re.sub(r"\[Errno (?:-?\d+|None)\] ", "", said)
    plain = in_plain_words(said)
    if plain:
        return NO_WRITING if writing and plain is NO_READING else plain
    if not said:
        return f"no reason was given ({type(error).__name__})"
    if isinstance(error, (ArithmeticError, AttributeError, LookupError, NameError, TypeError)):  # (nobody meant to say that)
        return f"something unexpected went wrong ({type(error).__name__}: {said})"
    return clause(said)
