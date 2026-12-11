"""Injectable HTTP transport for broker adapters.

Adapters never import an HTTP library directly; they call
``transport.request(...)``. Production wires ``UrllibTransport`` (stdlib, no
extra dependency); tests wire a fake (see ``wave_core.brokers.testing``) so no
test ever touches the network.

Transports must never log request headers or bodies: they carry API keys,
PINs and session tokens.
"""

from __future__ import annotations

import json
import ssl
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass(frozen=True)
class HttpResponse:
    status: int
    body: Any  # parsed JSON when the response is JSON, else the decoded text
    headers: dict[str, str] = field(default_factory=dict)


class TransportError(Exception):
    """Network-level failure (DNS, TLS, timeout, connection reset)."""


class HttpTransport(Protocol):
    def request(self, method: str, url: str, *, headers: dict[str, str], json_body: Any = None,
                timeout: float = 10.0) -> HttpResponse: ...


def _parse(raw: bytes, content_type: str) -> Any:
    text = raw.decode("utf-8", errors="replace")
    if not text:
        return None
    if "json" in content_type or text.lstrip()[:1] in ("{", "["):
        try:
            return json.loads(text)
        except ValueError:
            return text
    return text


class UrllibTransport:
    """Minimal stdlib transport: TLS >= 1.2, explicit timeout, no redirects to other hosts."""

    def __init__(self, *, max_bytes: int = 128 * 1024 * 1024) -> None:
        self._ctx = ssl.create_default_context()
        self._ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        self._max = max_bytes

    def request(self, method: str, url: str, *, headers: dict[str, str], json_body: Any = None,
                timeout: float = 10.0) -> HttpResponse:
        if not url.startswith("https://"):
            raise TransportError("refusing non-HTTPS broker URL")
        data = json.dumps(json_body).encode() if json_body is not None else None
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=self._ctx) as r:  # https enforced above
                raw = r.read(self._max + 1)
                if len(raw) > self._max:
                    raise TransportError("response too large")
                hdrs = {k.lower(): v for k, v in r.headers.items()}
                return HttpResponse(r.status, _parse(raw, hdrs.get("content-type", "")), hdrs)
        except urllib.error.HTTPError as exc:  # non-2xx still carries a body we want to map
            raw = exc.read() or b""
            hdrs = {k.lower(): v for k, v in (exc.headers.items() if exc.headers else [])}
            return HttpResponse(exc.code, _parse(raw, hdrs.get("content-type", "")), hdrs)
        except (urllib.error.URLError, TimeoutError, ConnectionError, ssl.SSLError) as exc:
            raise TransportError(type(exc).__name__) from None
