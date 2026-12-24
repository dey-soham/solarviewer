"""Failures of the network in words for the user (no Qt here)."""

import asyncio
import re
import socket
from urllib.error import HTTPError, URLError


def plain_reason(error) -> str:
    """Why a request failed, in a few words: an exception, or the response
    that aiohttp and parfive keep of a request that was refused."""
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
