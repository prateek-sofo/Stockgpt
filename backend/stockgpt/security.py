"""What stands between the public internet and the API.

The API is read-only for visitors: every answer is a file the pipeline already built, or a short-lived
copy of a public quote. This module holds the limits that keep it that way when the address is public:

  settings()      read once from the environment (see README, "Security")
  client_ip()     the visitor's address, taken from the proxy's header only when the proxy is local
  RateLimiter     requests per address per minute, in memory, bounded
  Outbound        a budget for calls this server makes to other sites on a visitor's behalf
  known_symbol()  only tickers the pipeline has on file reach the disk or another site
  may_refresh()   who may start the data refresh
  HEADERS         response headers every answer carries
"""
from __future__ import annotations

import hmac
import json
import os
import re
import threading
import time
from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass, field

from .config import ARTIFACT_DIR

SYMBOL = re.compile(r"[A-Z0-9][A-Z0-9.\-]{0,9}")
LOOPBACK = {"127.0.0.1", "::1", "localhost", "testclient"}


@dataclass(frozen=True)
class Settings:
    refresh: str = "off"                 # off | signed-in | open  (who may POST /api/run)
    refresh_token: str = ""              # if set, a caller with this token may refresh in any mode but "open"
    cors_origins: tuple[str, ...] = ()   # extra origins allowed to read the API; none by default (same origin only)
    allowed_hosts: tuple[str, ...] = ()  # Host headers accepted; empty = any (the proxy in front already checks)
    docs: bool = False                   # serve /docs and /openapi.json
    rate_per_min: int = 240              # any request, per address
    live_per_min: int = 40               # requests that can cause a call to another site, per address
    outbound_per_min: int = 90           # calls to other sites, whole server
    outbound_parallel: int = 4


def settings() -> Settings:
    env = os.environ.get
    split = lambda v: tuple(x.strip() for x in v.split(",") if x.strip())  # noqa: E731
    mode = env("STOCKGPT_REFRESH", "off").strip().lower()
    return Settings(refresh=mode if mode in ("off", "signed-in", "open") else "off",
                    refresh_token=env("STOCKGPT_REFRESH_TOKEN", "").strip(),
                    cors_origins=split(env("STOCKGPT_CORS_ORIGINS", "")),
                    allowed_hosts=split(env("STOCKGPT_ALLOWED_HOSTS", "")),
                    docs=env("STOCKGPT_DOCS", "0") == "1",
                    rate_per_min=int(env("STOCKGPT_RATE_PER_MIN", "240")),
                    live_per_min=int(env("STOCKGPT_LIVE_PER_MIN", "40")),
                    outbound_per_min=int(env("STOCKGPT_OUTBOUND_PER_MIN", "90")),
                    outbound_parallel=int(env("STOCKGPT_OUTBOUND_PARALLEL", "4")))


def client_ip(peer: str | None, forwarded_for: str | None) -> str:
    """The visitor's address. X-Forwarded-For is believed only when the connection comes from this
    machine (nginx in front of uvicorn); then the last entry is the one the nearest proxy added
    (CloudFront appends the viewer's address), which a visitor cannot forge."""
    peer = peer or "unknown"
    if peer in LOOPBACK and forwarded_for:
        last = forwarded_for.split(",")[-1].strip()
        if last and len(last) <= 45 and re.fullmatch(r"[0-9A-Fa-f:.]+", last):
            return last
    return peer


@dataclass
class RateLimiter:
    """At most `limit` requests per address in any 60 seconds. Memory is bounded: idle addresses are
    dropped, and past `max_keys` the oldest are dropped first."""
    limit: int
    window: float = 60.0
    max_keys: int = 20000
    _hits: dict[str, deque] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _swept: float = 0.0

    def allow(self, key: str, now: float | None = None) -> tuple[bool, int]:
        """(allowed, seconds until the next request would be allowed)."""
        now = time.monotonic() if now is None else now
        with self._lock:
            if now - self._swept > self.window:
                self._sweep(now)
            q = self._hits.get(key)
            if q is None:
                if len(self._hits) >= self.max_keys:
                    for k in list(self._hits)[: self.max_keys // 10]:
                        del self._hits[k]
                q = self._hits[key] = deque()
            while q and now - q[0] >= self.window:
                q.popleft()
            if len(q) >= self.limit:
                return False, max(1, int(self.window - (now - q[0])) + 1)
            q.append(now)
            return True, 0

    def _sweep(self, now: float) -> None:
        self._swept = now
        for k in [k for k, q in self._hits.items() if not q or now - q[-1] >= self.window]:
            del self._hits[k]


class Outbound:
    """Budget for calls to other sites (Yahoo) made while answering a visitor: a ceiling per minute for
    the whole server and a ceiling on how many run at once. When the budget is spent the caller serves
    what is already on disk or in memory, so a flood of requests cannot turn this server into a relay,
    tie up its worker threads, or get its address blocked by the other site."""

    def __init__(self, per_min: int, parallel: int):
        self._rate = RateLimiter(per_min)
        self._slots = threading.BoundedSemaphore(max(1, parallel))

    @contextmanager
    def slot(self):
        """Yields True if a call may be made now, False if the caller should use stored data."""
        if not self._slots.acquire(blocking=False):
            yield False
            return
        try:
            yield self._rate.allow("all")[0]
        finally:
            self._slots.release()


_symbols: tuple[float, frozenset[str]] = (0.0, frozenset())
_symbols_lock = threading.Lock()


def known_symbols() -> frozenset[str]:
    """Tickers the pipeline has on file (artifacts/all.json plus artifacts/tickers), reread when the
    list changes on disk."""
    global _symbols
    f = ARTIFACT_DIR / "all.json"
    try:
        stamp = f.stat().st_mtime
    except OSError:
        stamp = -1.0
    if stamp == _symbols[0] and _symbols[1]:
        return _symbols[1]
    with _symbols_lock:
        names: set[str] = set()
        if stamp > 0:
            try:
                doc = json.loads(f.read_text())
                i = doc["cols"].index("ticker") if "ticker" in doc.get("cols", []) else 0
                names.update(str(r[i]).upper() for r in doc.get("rows", []))
            except (ValueError, KeyError, IndexError, TypeError):
                pass
        d = ARTIFACT_DIR / "tickers"
        if d.is_dir():
            names.update(p.stem.upper() for p in d.glob("*.json"))
        _symbols = (stamp, frozenset(n for n in names if SYMBOL.fullmatch(n)))
        return _symbols[1]


def clean_symbol(raw: str) -> str | None:
    """The ticker in canonical form, or None if it is not shaped like one."""
    s = (raw or "").strip().upper()
    return s if SYMBOL.fullmatch(s) else None


def known_symbol(raw: str) -> str | None:
    s = clean_symbol(raw)
    return s if s and s in known_symbols() else None


def may_refresh(cfg: Settings, email: str | None, token: str | None) -> bool:
    """Who may start the data refresh (a job that runs for 20 to 40 minutes and uses paid services).

    open        anyone who can reach the API: for a laptop only
    signed-in   requests the sign-in proxy marked with a verified email address
    off         nobody (the timers still run it)
    A matching STOCKGPT_REFRESH_TOKEN is accepted in the signed-in and off modes."""
    if cfg.refresh == "open":
        return True
    if cfg.refresh_token and token and hmac.compare_digest(cfg.refresh_token.encode(), token.encode()):
        return True
    return cfg.refresh == "signed-in" and bool(email) and "@" in email


# The page loads only its own scripts, styles, images and data. Inline styles are allowed because the
# chart library sets them; inline scripts are not.
CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
       "font-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'self'; form-action 'self'; "
       "frame-ancestors 'none'")
HEADERS = {
    "Content-Security-Policy": CSP,
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=(), usb=(), interest-cohort=()",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Strict-Transport-Security": "max-age=31536000; includeSubDomains",
}


def cache_control(path: str) -> str:
    """How long a browser or CDN may keep an answer. Built files change a few times a day; live quotes
    every few seconds; the refresh status is never stored."""
    if path.startswith("/assets/"):
        return "public, max-age=31536000, immutable"      # file names carry a content hash
    if path.startswith("/api/run") or path == "/api/health":
        return "no-store"
    if path.startswith("/api/live/"):
        return "public, max-age=15"
    if path.startswith("/api/"):
        return "public, max-age=60"
    return "no-cache"                                     # the page shell: always revalidated
