"""What came over the network: failures in words for the user, and whether a
page is the list of a folder's files (no Qt here)."""

import asyncio
import re
import socket
from urllib.error import HTTPError, URLError


# What the page of a web folder has also when there is nothing in the folder
_FOLDER_PAGE = re.compile(r'index of|parent directory|href="(\.\./?"|\?C=)', re.IGNORECASE)
NO_FOLDER_PAGE = "a web page came in place of the list of files"


def folder_links(html):
    """The names of files and folders the page of a web folder links to. None
    if ``html`` is a page of another kind (that the archive is being
    repaired, say): what the folder holds is not known then."""
    names = re.findall(r'<a\s[^>]*?href="([^":?/][^":?]*)"', html)
    return [name.rstrip("/") for name in names] if names or _FOLDER_PAGE.search(html) else None


def plain_reason(error) -> str:
    """Why a request failed, in a few words: an exception, or the response
    that aiohttp and parfive keep of a request that was refused."""
    while type(error).__name__ in ("FailedDownload", "MultiPartDownloadError"):  # (parfive's, one round the other)
        error = getattr(error, "exception", None) or getattr(error, "response", None)
    if isinstance(error, URLError) and not isinstance(error, HTTPError):
        error = error.reason  # (often another exception)
    if isinstance(getattr(error, "os_error", None), OSError):  # (aiohttp's, round the real one)
        error = error.os_error
    if isinstance(error, (TimeoutError, asyncio.TimeoutError)):
        return "no answer in time"
    if isinstance(error, socket.gaierror):
        return "its address was not found (offline?)"
    if hasattr(error, "status") and hasattr(error, "reason"):
        return f"HTTP {error.status} {error.reason or ''}".strip()
    text = re.sub(r"\[Errno -?\d+\] ", "", " ".join(str(error).split()))
    return text[:300] or type(error).__name__
