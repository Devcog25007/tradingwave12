"""WaveAI LLM gateway: free-tier providers tried in priority order, with automatic failover.

Every provider speaks the OpenAI-compatible ``/chat/completions`` protocol, so one client covers all of them.
A provider is skipped when it has no API key, and put on cooldown when it answers 429 / quota exhausted /
5xx / timeout / unparseable output. When every LLM is exhausted the caller falls back to the deterministic
rule-based parser, so drafting never goes down.

Configuration (environment):
  LLM_PRIORITY        comma list of provider ids, highest first (default: gemini,groq,openrouter,cerebras,mistral,github)
  <ID>_API_KEY        key for each provider (GEMINI_API_KEY, GROQ_API_KEY, OPENROUTER_API_KEY, CEREBRAS_API_KEY,
                      MISTRAL_API_KEY, GITHUB_MODELS_TOKEN)
  <ID>_MODEL          optional model override per provider (e.g. GROQ_MODEL=llama-3.1-8b-instant)
  LLM_TIMEOUT_SECONDS request timeout per provider (default 45)
  LLM_COOLDOWN_SECONDS cooldown after a quota/rate-limit hit (default 900; a Retry-After header wins when larger)

  LLM_NO_TRAINING_PROVIDERS comma list of provider ids whose contract/tier the operator has verified excludes training
                      on prompts (FR-AI-005). Shown in /ai/providers; never inferred.
  AI_REQUIRE_NO_TRAINING  when true, providers not in LLM_NO_TRAINING_PROVIDERS are skipped (recommended in production)

Safety: the gateway only returns text/JSON. Tools live in ``tools.py`` behind a permission registry; the gateway itself
has no access to orders, brokers or risk limits. Callers must redact PII (``pii.py``) before building messages.
Token usage reported by the provider is exposed in the trace so ``metering.py`` can meter it per user and org.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from dataclasses import dataclass, field
from typing import Any

import httpx

log = logging.getLogger("tw_api.ai")


@dataclass(frozen=True)
class Provider:
    id: str
    label: str
    base_url: str
    key_env: str
    default_model: str
    extra_headers: dict[str, str] = field(default_factory=dict)
    model_hint: str = ""  # substring used to pick a replacement when the default model is retired (404)
    rotate_on_limit: bool = False  # on 429, try other models matching model_hint before cooling the provider down

    @property
    def api_key(self) -> str | None:
        return os.environ.get(self.key_env) or None

    @property
    def no_training_attested(self) -> bool:
        ids = {x.strip().lower() for x in os.environ.get("LLM_NO_TRAINING_PROVIDERS", "").split(",") if x.strip()}
        return self.id in ids

    @property
    def model(self) -> str:
        return os.environ.get(f"{self.id.upper()}_MODEL") or _RESOLVED.get(self.id) or self.default_model


_RESOLVED: dict[str, str] = {}  # provider id -> model discovered via /models after a 404


PROVIDERS: dict[str, Provider] = {
    p.id: p
    for p in (
        Provider("gemini", "Google Gemini", "https://generativelanguage.googleapis.com/v1beta/openai", "GEMINI_API_KEY",
                 "gemini-2.5-flash", model_hint="flash"),
        Provider("groq", "Groq", "https://api.groq.com/openai/v1", "GROQ_API_KEY", "llama-3.3-70b-versatile", model_hint="llama"),
        Provider("openrouter", "OpenRouter (free models)", "https://openrouter.ai/api/v1", "OPENROUTER_API_KEY",
                 "google/gemma-4-31b-it:free",
                 {"HTTP-Referer": "https://devcog25007.github.io/tradingwave12/", "X-Title": "TradingWave"}, model_hint=":free", rotate_on_limit=True),
        Provider("cerebras", "Cerebras", "https://api.cerebras.ai/v1", "CEREBRAS_API_KEY", "llama-3.3-70b", model_hint="llama"),
        Provider("mistral", "Mistral", "https://api.mistral.ai/v1", "MISTRAL_API_KEY", "mistral-small-latest", model_hint="small"),
        Provider("github", "GitHub Models", "https://models.github.ai/inference", "GITHUB_MODELS_TOKEN",
                 "openai/gpt-4o-mini"),
    )
}
DEFAULT_PRIORITY = "gemini,groq,openrouter,cerebras,mistral,github"


class ProviderError(Exception):
    def __init__(self, msg: str, *, exhausted: bool = False, retry_after: float | None = None,
                 model_missing: bool = False, rate_limited: bool = False) -> None:
        super().__init__(msg)
        self.rate_limited = rate_limited
        self.model_missing = model_missing
        self.exhausted = exhausted
        self.retry_after = retry_after


@dataclass
class _Health:
    cooldown_until: float = 0.0
    last_error: str | None = None
    successes: int = 0
    failures: int = 0
    last_used: float | None = None


class LLMGateway:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._health: dict[str, _Health] = {pid: _Health() for pid in PROVIDERS}
        self._model_cache: dict[str, tuple[float, list[str]]] = {}
        self._model_cooldown: dict[tuple[str, str], float] = {}
        self._tl = threading.local()

    # -------------------------------------------------------------- config
    @staticmethod
    def require_no_training() -> bool:
        return os.environ.get("AI_REQUIRE_NO_TRAINING", "false").strip().lower() in ("1", "true", "yes", "on")

    def usable(self, p: Provider) -> bool:
        return p.api_key is not None and (p.no_training_attested or not self.require_no_training())

    def configured(self) -> bool:
        """True when at least one provider in the priority list could be called (key present, terms allowed)."""
        return any(self.usable(p) for p in self.priority())

    @staticmethod
    def priority() -> list[Provider]:
        ids = [x.strip().lower() for x in os.environ.get("LLM_PRIORITY", DEFAULT_PRIORITY).split(",") if x.strip()]
        return [PROVIDERS[i] for i in ids if i in PROVIDERS]

    @staticmethod
    def _timeout() -> float:
        return float(os.environ.get("LLM_TIMEOUT_SECONDS", "45"))

    @staticmethod
    def _cooldown() -> float:
        return float(os.environ.get("LLM_COOLDOWN_SECONDS", "900"))

    # -------------------------------------------------------------- status
    def status(self) -> list[dict[str, Any]]:
        now = time.time()
        out = []
        for rank, p in enumerate(self.priority(), start=1):
            h = self._health[p.id]
            cooling = h.cooldown_until > now
            out.append({
                "rank": rank, "id": p.id, "label": p.label, "model": p.model,
                "configured": p.api_key is not None,
                "no_training_attested": p.no_training_attested,
                "state": "no_key" if p.api_key is None else (
                    "terms_blocked" if not self.usable(p) else ("cooldown" if cooling else "ready")),
                "cooldown_seconds_left": int(h.cooldown_until - now) if cooling else 0,
                "successes": h.successes, "failures": h.failures, "last_error": h.last_error,
            })
        return out

    def reset(self) -> None:
        with self._lock:
            self._health = {pid: _Health() for pid in PROVIDERS}
            self._model_cache = {}
            self._model_cooldown = {}
            _RESOLVED.clear()

    # -------------------------------------------------------------- calls
    def _call(self, p: Provider, messages: list[dict[str, str]], client: httpx.Client, model: str | None = None) -> str:
        if not (p.api_key or "").isascii():
            # A key copied from a masked field (bullets) can never authenticate.
            raise ProviderError("key contains non-ASCII characters (masked copy?)", exhausted=True, retry_after=3600)
        headers = {"Authorization": f"Bearer {p.api_key}", "Content-Type": "application/json", **p.extra_headers}
        body = {"model": model or p.model, "messages": messages, "temperature": 0.1,
                "response_format": {"type": "json_object"}}
        try:
            r = client.post(f"{p.base_url}/chat/completions", headers=headers, json=body, timeout=self._timeout())
        except httpx.TimeoutException as exc:
            raise ProviderError("timeout") from exc
        except httpx.HTTPError as exc:
            raise ProviderError(f"network: {type(exc).__name__}") from exc
        if r.status_code == 429 or r.status_code == 402:
            ra = r.headers.get("retry-after")
            raise ProviderError(f"quota/rate limit ({r.status_code})", exhausted=True, rate_limited=r.status_code == 429,
                                retry_after=float(ra) if ra and ra.replace(".", "", 1).isdigit() else None)
        if r.status_code in (401, 403):
            raise ProviderError(f"auth rejected ({r.status_code})", exhausted=True, retry_after=3600)
        if r.status_code == 404:
            raise ProviderError("model not found (404)", model_missing=True)
        if r.status_code >= 500:
            raise ProviderError(f"server error ({r.status_code})")
        if r.status_code >= 400:
            text = r.text[:300].lower()
            quota = any(w in text for w in ("quota", "exhaust", "rate limit", "limit reached", "credits"))
            raise ProviderError(f"http {r.status_code}", exhausted=quota)
        try:
            data = r.json()
            content = data["choices"][0]["message"]["content"] or ""
            u = data.get("usage") if isinstance(data, dict) else None
            self._tl.usage = {
                "prompt_tokens": int(u.get("prompt_tokens") or 0), "completion_tokens": int(u.get("completion_tokens") or 0),
            } if isinstance(u, dict) else None
            return content
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise ProviderError("malformed response") from exc

    def complete_json(self, system: str, user: str, *, client: httpx.Client | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
        """Return (parsed JSON, trace). Raises ``AllProvidersExhausted`` when no provider answered usefully."""
        return self.chat_json([{"role": "system", "content": system}, {"role": "user", "content": user}], client=client)

    def chat_json(self, messages: list[dict[str, str]], *, client: httpx.Client | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
        """Multi-turn variant of ``complete_json``: the provider must answer with one JSON object.

        The trace carries ``usage`` ({prompt_tokens, completion_tokens}, estimated from characters when the provider
        does not report it) for metering.
        """
        attempts: list[dict[str, Any]] = []
        own = client is None
        client = client or httpx.Client()
        try:
            for p in self.priority():
                h = self._health[p.id]
                if p.api_key is None:
                    attempts.append({"provider": p.id, "skipped": "no_key"})
                    continue
                if not self.usable(p):
                    attempts.append({"provider": p.id, "skipped": "terms_not_attested"})
                    continue
                if h.cooldown_until > time.time():
                    attempts.append({"provider": p.id, "skipped": "cooldown"})
                    continue
                t0 = time.perf_counter()
                self._tl.usage = None
                try:
                    try:
                        raw = self._call(p, messages, client)
                    except ProviderError as exc:
                        # Free-tier model names get retired: discover a current one and retry once.
                        if exc.model_missing and self._resolve_model(p, client):
                            raw = self._call(p, messages, client)
                        elif exc.rate_limited and p.rotate_on_limit:
                            raw = self._rotate(p, messages, client, exc, attempts)
                        else:
                            raise
                    data = _parse_json(raw)
                except ProviderError as exc:
                    self._fail(p, exc)
                    attempts.append({"provider": p.id, "error": str(exc), "ms": int((time.perf_counter() - t0) * 1000)})
                    continue
                with self._lock:
                    h.successes += 1
                    h.last_used = time.time()
                    h.last_error = None
                attempts.append({"provider": p.id, "ok": True, "ms": int((time.perf_counter() - t0) * 1000)})
                usage = getattr(self._tl, "usage", None) or {
                    "prompt_tokens": sum(len(m.get("content", "")) for m in messages) // 4,
                    "completion_tokens": len(raw) // 4, "estimated": True}
                return data, {"provider": p.id, "label": p.label, "model": p.model, "attempts": attempts, "usage": usage}
        finally:
            if own:
                client.close()
        raise AllProvidersExhausted(attempts)

    def _free_models(self, p: Provider, client: httpx.Client) -> list[str]:
        """Models matching the provider's hint, cached for an hour (OpenRouter's free list changes often)."""
        cached = self._model_cache.get(p.id)
        if cached and cached[0] > time.time():
            return cached[1]
        try:
            r = client.get(f"{p.base_url}/models", headers={"Authorization": f"Bearer {p.api_key}", **p.extra_headers},
                           timeout=self._timeout())
            ids = [str(m.get("id", "")) for m in r.json().get("data", [])] if r.status_code == 200 else []
        except (httpx.HTTPError, ValueError, AttributeError):
            ids = []
        bad = ("embed", "image", "tts", "audio", "guard", "toolcall", "1.7b", "nano")
        ids = [i for i in ids if p.model_hint in i.lower() and not any(b in i.lower() for b in bad)]
        self._model_cache[p.id] = (time.time() + 3600, ids)
        return ids

    def _rotate(self, p: Provider, messages: list[dict[str, str]], client: httpx.Client, first: ProviderError,
                attempts: list[dict[str, Any]]) -> str:
        """The current model is rate-limited: try up to 3 other matching models, remembering the one that answers."""
        now = time.time()
        with self._lock:
            self._model_cooldown[(p.id, p.model)] = now + 300
        last = first
        tried = 0
        for m in self._free_models(p, client):
            if tried >= 3:
                break
            if self._model_cooldown.get((p.id, m), 0) > now:
                continue
            tried += 1
            try:
                raw = self._call(p, messages, client, model=m)
            except ProviderError as exc:
                attempts.append({"provider": p.id, "model": m, "error": str(exc)})
                with self._lock:
                    self._model_cooldown[(p.id, m)] = now + 300
                last = exc
                if not (exc.rate_limited or exc.model_missing or "server error" in str(exc) or exc.args[0] == "timeout"):
                    raise
                continue
            if not os.environ.get(f"{p.id.upper()}_MODEL"):
                _RESOLVED[p.id] = m
            log.warning("LLM provider %s: rotated to %s after rate limit", p.id, m)
            return raw
        raise last

    def _resolve_model(self, p: Provider, client: httpx.Client) -> bool:
        """After a 404, list the provider's models and switch to one matching its hint. Returns True on a switch."""
        if os.environ.get(f"{p.id.upper()}_MODEL") or not p.model_hint:
            return False
        try:
            r = client.get(f"{p.base_url}/models", headers={"Authorization": f"Bearer {p.api_key}", **p.extra_headers},
                           timeout=self._timeout())
            ids = [str(m.get("id", "")) for m in r.json().get("data", [])] if r.status_code == 200 else []
        except (httpx.HTTPError, ValueError, AttributeError):
            return False
        ids = [i.split("/", 1)[1] if i.startswith("models/") else i for i in ids]
        bad = ("embed", "image", "tts", "audio", "vision", "live", "guard", "preview", "exp", "thinking")
        cands = [i for i in ids if p.model_hint in i.lower() and not any(b in i.lower() for b in bad) and i != p.model]
        if not cands:
            return False
        cands.sort(key=lambda i: ("lite" in i, "latest" not in i, i), reverse=False)
        _RESOLVED[p.id] = cands[0]
        log.warning("LLM provider %s: model not found, switched to %s", p.id, cands[0])
        return True

    def _fail(self, p: Provider, exc: ProviderError) -> None:
        with self._lock:
            h = self._health[p.id]
            h.failures += 1
            h.last_error = str(exc)
            # Quota/auth: long cooldown. Transient (5xx, timeout, bad output): short cooldown so the next request moves on.
            wait = max(self._cooldown(), exc.retry_after or 0) if exc.exhausted else 60.0
            h.cooldown_until = time.time() + wait
        log.warning("LLM provider %s failed (%s); cooling down", p.id, exc)


class AllProvidersExhausted(Exception):
    def __init__(self, attempts: list[dict[str, Any]]) -> None:
        super().__init__("all LLM providers unavailable")
        self.attempts = attempts


def _parse_json(raw: str) -> dict[str, Any]:
    s = raw.strip()
    if s.startswith("```"):
        s = s.strip("`")
        s = s[s.find("{"):]
    start, end = s.find("{"), s.rfind("}")
    if start < 0 or end <= start:
        raise ProviderError("no JSON in output")
    try:
        data = json.loads(s[start:end + 1])
    except json.JSONDecodeError as exc:
        raise ProviderError("invalid JSON in output") from exc
    if not isinstance(data, dict):
        raise ProviderError("JSON is not an object")
    return data


gateway = LLMGateway()
