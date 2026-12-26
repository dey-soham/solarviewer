"""What came over the network: failures in words for the user, and whether a
page is the list of a folder's files (no Qt here)."""

import asyncio
import re
import socket
from html import unescape
from http.client import responses
from urllib.error import HTTPError, URLError
from urllib.parse import unquote


# What the page of a web folder has also when there is nothing in the folder
_FOLDER_PAGE = re.compile(r'index of|parent directory|href="(\.\./?"|\?C=)', re.IGNORECASE)
_LINK = re.compile(r'<a\s[^>]*?href="([^":?/][^":?]*)"[^>]*>\s*([^<]*)')
NO_FOLDER_PAGE = "a web page came in place of the list of files"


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


def plain_reason(error) -> str:
    """Why a request failed, in a few words: an exception, or the response
    that aiohttp and parfive keep of a request that was refused."""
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
    if isinstance(error, (TimeoutError, asyncio.TimeoutError)):
        return "no answer in time"
    if isinstance(error, socket.gaierror):
        return "its address was not found (offline?)"
    # (zeep, that asks the VSO, says status_code, and keeps the answer it could
    # not read as content, a JSON error as doc)
    code = getattr(error, "status", None) or getattr(error, "status_code", None)
    if code in (None, 200):  # (the text of a refusal says no more than its code, and may still be on its way)
        answer = getattr(error, "doc", getattr(error, "content", None))
        if isinstance(answer, (str, bytes)):
            page = re.search("<html|<!doctype html", answer if isinstance(answer, str) else answer.decode("utf-8", "replace"), re.IGNORECASE)
            return "a web page came in place of its answer" if page else "its answer could not be read"
    if code:
        said = str(getattr(error, "reason", None) or "")
        if not said or "://" in said:  # (drms puts the whole address it asked there)
            said = responses.get(code, "")
        return f"HTTP {code} {said}".strip()
    text = re.sub(r"\[Errno -?\d+\] ", "", " ".join(str(error).split()))
    return text[:300] or type(error).__name__
