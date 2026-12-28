#!/usr/bin/env python3
"""
Rate Limiting and Caching utilities for HTTP requests.

Prevents IP blocking by enforcing delays between requests and caching responses.
"""

import time
import hashlib
import json
import logging
import re
from pathlib import Path
from datetime import datetime, timedelta
from typing import Optional, Dict, Any
import requests
from threading import Lock

from ..version import __version__
from .network import once_more, patience

logger = logging.getLogger(__name__)

_RESPONSE_FILE = re.compile(r"[0-9a-f]{32}\.json")  # (see _get_cache_key)


class RateLimitedSession:
    """
    HTTP session with automatic rate limiting per domain.

    Enforces minimum delay between consecutive requests to the same domain
    to prevent triggering anti-bot protection.
    """

    def __init__(self, min_delay: float = 0.5):
        """
        Initialize rate-limited session.

        Args:
            min_delay: Minimum seconds between requests to same domain (default 0.5)
        """
        self.session = requests.Session()
        self.min_delay = min_delay
        self.last_request_time: Dict[str, float] = {}
        self.lock = Lock()

        # Say who is asking: solarmonitor.org answers an old browser's
        # User-Agent with a JavaScript bot check instead of the file
        self.session.headers.update({"User-Agent": f"SolarViewer/{__version__} (python-requests)"})

    def _get_domain(self, url: str) -> str:
        """Extract domain from URL."""
        from urllib.parse import urlparse

        return urlparse(url).netloc

    def _enforce_rate_limit(self, domain: str):
        """Wait until the minimum delay since the last request to this domain
        is over. (Not with the lock held: the other domains need not wait.)"""
        with self.lock:
            now = time.monotonic()
            turn = max(now, self.last_request_time.get(domain, -self.min_delay) + self.min_delay)
            self.last_request_time[domain] = turn
        if turn > now:
            time.sleep(turn - now)

    def get(self, url: str, **kwargs) -> requests.Response:
        """
        Perform GET request with automatic rate limiting.

        Args:
            url: URL to fetch
            **kwargs: Additional arguments passed to requests.get()

        Returns:
            Response object

        Raises:
            requests.exceptions.RequestException: On HTTP errors
        """
        domain = self._get_domain(url)
        self._enforce_rate_limit(domain)

        timeout = kwargs.get("timeout", 30)
        kwargs["timeout"] = patience(timeout) if isinstance(timeout, (int, float)) else timeout

        response = once_more(self.session.get, url, **kwargs)

        # Handle rate limiting responses
        if response.status_code == 429:
            raise requests.exceptions.HTTPError(
                "Rate limit exceeded. Please wait before making more requests.",
                response=response,
            )
        elif response.status_code == 403:
            # Could be IP block or other forbidden access
            raise requests.exceptions.HTTPError(
                "Access forbidden. Your IP may be temporarily blocked. Please try again later.",
                response=response,
            )

        response.raise_for_status()
        return response


class CachedSession(RateLimitedSession):
    """
    Rate-limited session with file-based response caching.

    Caches successful responses to disk with configurable TTL.
    Prevents redundant requests and speeds up repeated fetches.
    Those too old to be used go as the next session starts.
    """

    def __init__(
        self,
        min_delay: float = 0.5,
        cache_ttl_hours: int = 24,
        cache_dir: Optional[Path] = None,
    ):
        """
        Initialize cached session.

        Args:
            min_delay: Minimum seconds between requests to same domain
            cache_ttl_hours: How long to keep cached responses (default 24 hours)
            cache_dir: Directory for cache storage (default ~/.cache/solarviewer/)
        """
        super().__init__(min_delay)
        self.cache_ttl = timedelta(hours=cache_ttl_hours)

        if cache_dir is None:
            cache_dir = Path.home() / ".cache" / "solarviewer"

        self.cache_dir = Path(cache_dir)
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
        except OSError as e:  # (what comes is not kept then, but it comes)
            logger.warning(f"No answers are kept in {self.cache_dir}: {e}")
        self._forget_old_responses()

    def _get_cache_key(self, url: str) -> str:
        """Generate cache key from URL."""
        return hashlib.md5(url.encode()).hexdigest()

    def _get_cache_path(self, cache_key: str) -> Path:
        """Get path to cache file for given key."""
        return self.cache_dir / f"{cache_key}.json"

    def _load_from_cache(self, cache_path: Path) -> Optional[Dict[str, Any]]:
        """The cached response, if there is one not older than the TTL."""
        try:
            with open(cache_path, "r") as f:
                cached = json.load(f)
            age = datetime.now() - datetime.fromisoformat(cached["timestamp"])
        except (OSError, ValueError, KeyError):  # (none, or half written)
            return None
        return cached if age < self.cache_ttl else None

    def _save_to_cache(self, cache_path: Path, url: str, response: requests.Response):
        """Save response to cache."""
        if _is_bot_check(response.text):
            return
        try:
            cache_data = {
                "timestamp": datetime.now().isoformat(),
                "url": url,
                "status_code": response.status_code,
                "content": response.text,
                "headers": dict(response.headers),
            }

            with open(cache_path, "w") as f:
                json.dump(cache_data, f)
        except (IOError, TypeError):
            # Silently fail if caching doesn't work
            pass

    def get(self, url: str, use_cache: bool = True, **kwargs) -> requests.Response:
        """
        Perform GET request with caching.

        Args:
            url: URL to fetch
            use_cache: Whether to use cached response if available
            **kwargs: Additional arguments passed to requests.get()

        Returns:
            Response object (either from cache or fresh request)
        """
        cache_key = self._get_cache_key(url)
        cache_path = self._get_cache_path(cache_key)

        # Try to load from cache
        if use_cache:
            cached = self._load_from_cache(cache_path)
            if cached and not _is_bot_check(cached.get("content", "")):
                # Create a mock response object from cached data
                response = requests.Response()
                response.status_code = cached["status_code"]
                response._content = cached["content"].encode()
                response.headers.update(cached["headers"])
                response.url = url
                response.from_cache = True  # Custom attribute to indicate cache hit
                return response

        # Not in cache or cache disabled, fetch fresh
        response = super().get(url, **kwargs)

        # Cache successful responses
        if response.status_code == 200:
            self._save_to_cache(cache_path, url, response)

        response.from_cache = False
        return response

    def _forget_old_responses(self):
        """Delete the responses older than the TTL."""
        oldest = time.time() - self.cache_ttl.total_seconds()
        for cache_file in self.cache_dir.glob("*.json"):
            try:
                if _RESPONSE_FILE.fullmatch(cache_file.name) and cache_file.stat().st_mtime < oldest:
                    cache_file.unlink()
            except OSError:
                pass  # (another process was faster)


def _is_bot_check(text):
    """True for a page that asks the browser to prove itself (a JavaScript
    challenge) instead of the file asked for."""
    head = text[:500]
    return head.lstrip().startswith("<script") and "sha512" in head


# Global cached session instance for reuse across modules
_global_session: Optional[CachedSession] = None
_making_session = Lock()


def get_global_session(
    min_delay: float = 0.5, cache_ttl_hours: int = 24
) -> CachedSession:
    """
    Get or create global cached session instance.

    This allows multiple modules to share the same session and benefit from
    shared rate limiting and caching.

    Args:
        min_delay: Minimum seconds between requests
        cache_ttl_hours: Cache validity period

    Returns:
        Global CachedSession instance
    """
    global _global_session
    with _making_session:  # (several threads can be the first to ask)
        if _global_session is None:
            _global_session = CachedSession(
                min_delay=min_delay, cache_ttl_hours=cache_ttl_hours
            )
    return _global_session
