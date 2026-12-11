"""Fixed-window rate limiting: Redis when REDIS_URL is set and reachable, else in-memory.

In-memory limits are per process; with several API replicas Redis is required
for a shared budget. Auth endpoints get a much tighter budget per client IP.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Any

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from .config import Settings

log = logging.getLogger("tw_api.ratelimit")
AUTH_PATHS = ("/auth/login", "/auth/signup", "/auth/mfa/verify")
WINDOW = 60


class MemoryBackend:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._counts: dict[str, tuple[int, int]] = {}

    def hit(self, key: str, window: int) -> int:
        now_w = int(time.time()) // window
        with self._lock:
            w, n = self._counts.get(key, (now_w, 0))
            if w != now_w:
                w, n = now_w, 0
            n += 1
            self._counts[key] = (w, n)
            if len(self._counts) > 100_000:  # bound memory: drop stale windows
                self._counts = {k: v for k, v in self._counts.items() if v[0] == now_w}
            return n


class RedisBackend:
    def __init__(self, url: str) -> None:
        import redis

        self._r = redis.Redis.from_url(url, socket_timeout=0.2, socket_connect_timeout=0.2)
        self._r.ping()

    def hit(self, key: str, window: int) -> int:
        k = f"rl:{key}:{int(time.time()) // window}"
        pipe = self._r.pipeline()
        pipe.incr(k)
        pipe.expire(k, window + 1)
        n, _ = pipe.execute()
        return int(n)


def make_backend(settings: Settings) -> Any:
    if settings.redis_url:
        try:
            return RedisBackend(settings.redis_url)
        except Exception as exc:  # noqa: BLE001 - any connection problem -> fallback
            log.warning("Redis unavailable for rate limiting (%s); using in-memory limiter", exc)
    return MemoryBackend()


class RateLimitMiddleware:
    def __init__(self, app: ASGIApp, settings: Settings, backend: Any | None = None) -> None:
        self.app = app
        self.settings = settings
        self.backend = backend or make_backend(settings)
        self.fallback = MemoryBackend()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not self.settings.rate_limit_enabled or scope.get("method") == "OPTIONS":
            await self.app(scope, receive, send)
            return
        req = Request(scope)
        path = req.url.path
        is_auth = any(path.endswith(p) for p in AUTH_PATHS)
        limit = self.settings.rate_limit_auth if is_auth else self.settings.rate_limit_default
        ip = req.client.host if req.client else "unknown"
        key = f"{'auth' if is_auth else 'api'}:{ip}"
        try:
            n = self.backend.hit(key, WINDOW)
        except Exception as exc:  # noqa: BLE001 - Redis hiccup must not take the API down
            log.warning("rate-limit backend error (%s); using in-memory fallback", exc)
            n = self.fallback.hit(key, WINDOW)
        if n > limit:
            retry = WINDOW - int(time.time()) % WINDOW
            resp = JSONResponse(
                {"detail": "Too many requests; slow down and retry shortly."},
                status_code=429,
                headers={"Retry-After": str(retry), "X-RateLimit-Limit": str(limit), "X-RateLimit-Remaining": "0"},
            )
            await resp(scope, receive, send)
            return

        remaining = str(max(0, limit - n))

        async def send_with_headers(message: Any) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                headers += [(b"x-ratelimit-limit", str(limit).encode()), (b"x-ratelimit-remaining", remaining.encode())]
                message["headers"] = headers
            await send(message)

        await self.app(scope, receive, send_with_headers)
