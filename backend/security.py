"""Request-level security helpers for the Nirapod AI API.

* client_ip(): the caller's address from a header the client cannot forge.
  On Render the service sits behind Cloudflare, which overwrites
  CF-Connecting-IP on every request; X-Forwarded-For is NOT trusted because
  clients can set it themselves (that allowed the old login limit to be bypassed).
* SlidingWindowLimiter: thread-safe in-memory rate limiting with bounded memory.

The limits are per server process. The free Render plan runs one process; a
multi-instance deployment would need a shared store such as Redis.
"""
from __future__ import annotations

import ipaddress
import os
import threading
import time
from collections import defaultdict, deque

# Header set by a trusted proxy in front of the app. Leave empty for local use.
TRUSTED_IP_HEADER = os.getenv("NIRAPOD_CLIENT_IP_HEADER", "cf-connecting-ip").strip().lower()


def _valid_ip(value: str) -> str | None:
    try:
        return str(ipaddress.ip_address(value.strip()))
    except ValueError:
        return None


def client_ip(request) -> str:
    if TRUSTED_IP_HEADER:
        header_ip = _valid_ip(request.headers.get(TRUSTED_IP_HEADER, ""))
        if header_ip:
            return header_ip
    # Direct connection (local development). Never parse X-Forwarded-For here.
    scope_client = request.scope.get("client") if hasattr(request, "scope") else None
    if scope_client and scope_client[0]:
        return scope_client[0]
    return "unknown"


class SlidingWindowLimiter:
    """Allow at most `limit` events per `window` seconds for each key."""

    def __init__(self, limit: int, window: float, max_keys: int = 50_000):
        self.limit = limit
        self.window = window
        self.max_keys = max_keys
        self._events: dict[str, deque] = defaultdict(deque)
        self._lock = threading.Lock()

    def _trim(self, key: str, now: float) -> deque:
        events = self._events[key]
        while events and now - events[0] > self.window:
            events.popleft()
        return events

    def blocked(self, key: str) -> bool:
        now = time.monotonic()
        with self._lock:
            events = self._trim(key, now)
            if not events:
                self._events.pop(key, None)
            return len(events) >= self.limit

    def add(self, key: str) -> None:
        now = time.monotonic()
        with self._lock:
            if len(self._events) >= self.max_keys:
                self._evict(now)
            self._trim(key, now).append(now)

    def hit(self, key: str) -> bool:
        """Record an event; return True if the key was already over the limit."""
        now = time.monotonic()
        with self._lock:
            if len(self._events) >= self.max_keys:
                self._evict(now)
            events = self._trim(key, now)
            if len(events) >= self.limit:
                return True
            events.append(now)
            return False

    def reset(self, key: str) -> None:
        with self._lock:
            self._events.pop(key, None)

    def retry_after(self, key: str) -> int:
        with self._lock:
            events = self._events.get(key)
            if not events:
                return 0
            return max(1, int(self.window - (time.monotonic() - events[0])) + 1)

    def _evict(self, now: float) -> None:
        for key in [k for k, ev in self._events.items() if not ev or now - ev[-1] > self.window]:
            self._events.pop(key, None)
        if len(self._events) >= self.max_keys:  # still full: drop the oldest half
            for key in sorted(self._events, key=lambda k: self._events[k][-1])[: self.max_keys // 2]:
                self._events.pop(key, None)


# Failed sign-in / reset attempts per client address (5 minutes).
AUTH_FAILURES_PER_IP = SlidingWindowLimiter(limit=10, window=300)
# Failed sign-ins per account, whatever address they come from (15 minutes).
LOGIN_FAILURES_PER_ACCOUNT = SlidingWindowLimiter(limit=10, window=900)
# Accounts created per address (1 hour).
REGISTRATIONS_PER_IP = SlidingWindowLimiter(limit=int(os.getenv("NIRAPOD_REGISTRATIONS_PER_HOUR", "5")), window=3600)
# Password-reset emails per address (1 hour).
RESET_REQUESTS_PER_IP = SlidingWindowLimiter(limit=5, window=3600)
# Work per signed-in user.
SCANS_PER_MINUTE = SlidingWindowLimiter(limit=30, window=60)
SCANS_PER_DAY = SlidingWindowLimiter(limit=1000, window=86_400)
CHAT_PER_MINUTE = SlidingWindowLimiter(limit=15, window=60)
CHAT_PER_DAY = SlidingWindowLimiter(limit=200, window=86_400)
SUBMISSIONS_PER_HOUR = SlidingWindowLimiter(limit=10, window=3600)
