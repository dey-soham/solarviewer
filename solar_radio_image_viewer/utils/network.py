"""What came over the network: failures in words for the user, and whether a
page is the list of a folder's files; how long to wait for a server, and one
that is asked by FTP (no Qt here)."""

import asyncio
import ftplib
import math
import re
import socket
import ssl
import time
from html import unescape
from http.client import IncompleteRead, responses
from urllib.error import HTTPError, URLError
from urllib.parse import unquote

from .reasons import BROKE_OFF, NO_ANSWER, OF_THE_WAY, OFFLINE, in_its_words, why_failed

# What the page of a web folder has also when there is nothing in the folder
_FOLDER_PAGE = re.compile(r'index of|parent directory|href="(\.\./?"|\?C=)', re.IGNORECASE)
_LINK = re.compile(r'<a\s[^>]*?href="([^":?/][^":?]*)"[^>]*>\s*([^<]*)')
NO_FOLDER_PAGE = "a web page came in place of the list of files"
CONNECT_WITHIN = 10  # seconds: a server that is there takes a connection at once, also over a weak network
AGAIN_AFTER = 1  # second: when a server that hung up is asked once more
TRY_AGAIN_S = 300  # whether IPv6 leads anywhere is found out again after so long, if nobody was reached
HUNG_UP = (ConnectionResetError, ConnectionAbortedError, ssl.SSLEOFError)


def patience(seconds):
    """The ``timeout`` of a request that may take ``seconds`` to be answered.
    Where nobody is there it gives up much sooner: each of a server's addresses,
    IPv6 and IPv4, is tried for the whole of the first number."""
    return min(CONNECT_WITHIN, seconds), seconds


def _hung_up(error):
    """Whether ``error``, or what is inside it, says that the server ended the
    connection instead of answering."""
    while error is not None and not isinstance(error, HUNG_UP):
        reason = getattr(error, "reason", None)  # (urllib's)
        error = reason if isinstance(reason, BaseException) else error.__cause__ or error.__context__
    return error is not None


def once_more(ask, *args, **keys):
    """``ask(…)``, a request; and again if the server hangs up. Some do so to a
    first request now and then, CDAW above all, and answer the next."""
    try:
        return ask(*args, **keys)
    except OSError as e:
        if not _hung_up(e):
            raise
    time.sleep(AGAIN_AFTER)
    return ask(*args, **keys)


_tried = {}  # the hosts that prefer_ipv4 has tried, and until when that holds (time.monotonic)
_ipv4_first = False


def _reaches(info):
    """Whether the address ``info``, as getaddrinfo gives it, takes a connection."""
    try:
        with socket.socket(info[0], socket.SOCK_STREAM) as s:
            s.settimeout(3)
            s.connect(info[4])
        return True
    except OSError:
        return False


def prefer_ipv4(host):
    """Whether name lookups put the IPv4 addresses first in this process: from
    now on if ``host`` is reached by IPv4 and not by IPv6. Some networks hand out
    IPv6 addresses (often NAT64 ones) that do not route, and Python waits for each
    of them to time out before it tries IPv4, which makes every search and
    download minutes slow. A host is tried once, but again if its name was not
    found, and after a while if it was reached by neither: there can be a
    network by then."""
    global _ipv4_first
    if _ipv4_first or time.monotonic() < _tried.get(host, 0):
        return _ipv4_first
    _tried[host] = math.inf
    try:
        infos = socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)
    except OSError:
        del _tried[host]
        return False
    v6 = [i for i in infos if i[0] == socket.AF_INET6]
    v4 = [i for i in infos if i[0] == socket.AF_INET]
    if not v6 or not v4 or _reaches(v6[0]):
        return False
    if not _reaches(v4[0]):
        _tried[host] = time.monotonic() + TRY_AGAIN_S
        return False
    real = socket.getaddrinfo

    def ipv4_first(*args, **kwargs):
        return sorted(real(*args, **kwargs), key=lambda i: i[0] != socket.AF_INET)

    socket.getaddrinfo = ipv4_first
    _ipv4_first = True
    print("IPv6 does not reach the data centres from here; using IPv4.", flush=True)
    return True


class FtpServer(ftplib.FTP):
    """The server ``host``, asked for files without an account."""

    def __init__(self, host, timeout):
        connect, answer = patience(timeout)
        super().__init__(host, timeout=connect)
        self.timeout = answer
        self.sock.settimeout(answer)
        self.login()

    def makepasv(self):
        """The address and port a file will come from. A phone's network, which
        may translate between IPv4 and IPv6, can give the answer to PASV in the
        form of that to EPSV (RFC 6384), which Python takes for a fault."""
        try:
            return super().makepasv()
        except ftplib.error_reply as e:
            answer = str(e)
            if not answer.startswith("229"):
                raise
            return ftplib.parse229(answer, self.sock.getpeername())

    def __exit__(self, *failure):
        if failure[0] is not None:  # (it is not waited for again, to say goodbye)
            self.close()
        super().__exit__(*failure)


def _is_name(text, name):
    """Whether a link's ``text`` is the ``name`` it leads to, as in the page
    of a folder (which cuts a long one short: "spectrum_2024..>")."""
    text = unescape(text).strip().rstrip("/.>")
    return bool(text) and unquote(unescape(name)).startswith(text)


def folder_links(html):
    """The names of files and folders the page of a web folder links to. None
    if ``html`` is a page of another kind (that the archive is being repaired,
    or a network's sign-in): what the folder holds is not known then."""
    links = _LINK.findall(html)
    if not _FOLDER_PAGE.search(html) and not any(_is_name(text, name) for name, text in links):
        return None
    return [name.rstrip("/") for name, _ in links]


def _own_error(error):
    """The error itself, or the answer that was no good, of ``error``, which libraries
    have put others round."""
    while type(error).__name__ in ("FailedDownload", "MultiPartDownloadError"):  # (parfive's, one round the other)
        error = getattr(error, "exception", None) or getattr(error, "response", None)
    if "first error is shown above" in str(error):  # (sunpy's, of a file with several addresses)
        error = error.__cause__ or error
    if isinstance(error, URLError) and not isinstance(error, HTTPError):
        error = error.reason  # (often another exception)
    while type(error).__module__ in ("requests.exceptions", "urllib3.exceptions"):  # (round the answer, or the connection's own error)
        inner = getattr(error, "response", None)
        inner = (error.__cause__ or error.__context__) if inner is None else inner
        if inner is None:
            break
        error = inner
    if isinstance(getattr(error, "os_error", None), OSError):  # (aiohttp's, round the real one)
        error = error.os_error
    return error


def _answered(error):
    """HTTP's code of the answer that ``error`` is or holds, and what was wrong with one
    that was no refusal ("" if nothing is known of it)."""
    # (zeep, that asks the VSO, says status_code, and keeps the answer it could
    # not read as content, a JSON error as doc)
    code = getattr(error, "status", None) or getattr(error, "status_code", None)
    if code in (None, 200):  # (the text of a refusal says no more than its code, and may still be on its way)
        answer = getattr(error, "doc", getattr(error, "content", None))
        if isinstance(answer, (str, bytes)):
            page = re.search("<html|<!doctype html", answer if isinstance(answer, str) else answer.decode("utf-8", "replace"), re.IGNORECASE)
            return None, "a web page came in place of its answer" if page else "its answer could not be read"
    return code, ""


def plain_reason(error) -> str:
    """Why a request failed, as ``why_failed`` says it, the end of a sentence: of an
    exception, or of the response that aiohttp and parfive keep of a request that was
    refused."""
    error = _own_error(error)
    if isinstance(error, (TimeoutError, asyncio.TimeoutError)) or "Timeout" in type(error).__name__:
        return NO_ANSWER
    # (a ConnectionError of no kind is one that a program raises itself, to say something)
    if isinstance(error, (ConnectionError, IncompleteRead)) and type(error) is not ConnectionError and not getattr(error, "errno", None):
        return BROKE_OFF
    if isinstance(error, socket.gaierror):  # (the addresses that are asked for here are those of archives)
        return OFFLINE
    code, said = _answered(error)
    if said:
        return said
    if code:
        return f"the server does not have it (HTTP {code})" if code in (404, 410) else refused("the server", code)
    if isinstance(error, OSError) and error.errno:
        return why_failed(error)
    return in_its_words(error, " ".join(str(error).split())[:300])


def noted_reason(error) -> str:
    """Why a request failed, as the history in a file tells it: in the words that the
    system and the servers have for it, those of the versions before this one."""
    error = _own_error(error)
    if isinstance(error, (TimeoutError, asyncio.TimeoutError)):
        return NO_ANSWER
    if isinstance(error, socket.gaierror):
        return "its address was not found (offline?)"
    code, said = _answered(error)
    if said:
        return said
    if code:
        reason = str(getattr(error, "reason", None) or "")
        if not reason or "://" in reason:  # (drms puts the whole address it asked there)
            reason = responses.get(code, "")
        return f"HTTP {code} {reason}".strip()
    text = re.sub(r"\[Errno -?\d+\] ", "", " ".join(str(error).split()))
    return text[:300] or type(error).__name__


def not_reached(who, error):
    """That a server could not be asked, the same sentence for each, without its full
    stop: "Helioviewer could not be reached: this computer seems to be offline". Why is
    left out if ``error`` tells nothing that a user would know."""
    why = plain_reason(error)
    return f"{who} could not be reached" + (f": {why}" if why in OF_THE_WAY else "")


def refused(who, code):
    """That a server answered with HTTP's ``code`` (None: not known) in place of what it
    was asked for, the same sentence for each, without its full stop."""
    return f"{who} {refusal(code)}"


def refusal(code):
    """What ``refused`` says of a server, to go behind its name."""
    said = "had a fault" if code and code >= 500 else "refused the request"
    return said + (f" (HTTP {code})" if code else "")
