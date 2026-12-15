"""Google Gemini provider adapter (Phase 4.53).

Official REST API only: POST
``https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent``
with the ``X-goog-api-key`` header and ``contents[].parts[].text`` input.
The API key comes from backend environment configuration, is sent only
as that header, and is never included in exceptions, logs, status
payloads, or return values.

Gemini is a conversational layer, never a medical authority: callers
(ChatService) gate every call behind the deterministic safety engine
and verified-evidence retrieval, and validate every reply before use.
This module only talks to the provider, with bounded retries for
transient failures (429/5xx/timeouts) and structured, key-free errors.
"""

import json
import logging
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)

PROVIDER_NAME = "gemini"
ENDPOINT_TEMPLATE = (
    "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
)

_MAX_ATTEMPTS = 3
_RETRYABLE_STATUSES = {429, 500, 502, 503, 504}
_MAX_HISTORY_TURNS = 6
_MAX_HISTORY_TEXT_CHARS = 1000

# Transport contract: (url, headers, body_bytes, timeout_seconds) ->
# (status_code, headers_dict, body_bytes). Injectable for tests; the
# default is a plain urllib POST (no new dependency).
Transport = Callable[[str, dict, bytes, float], tuple[int, dict, bytes]]


class GeminiError(Exception):
    """Base provider error. Messages never contain the API key."""

    provider_status: int | None = None


class GeminiNotConfigured(GeminiError):
    """LLM disabled, wrong provider, or missing key/model."""


class GeminiAuthError(GeminiError):
    """401/403 from the provider (bad/revoked key). Not retried."""


class GeminiRequestError(GeminiError):
    """400/other 4xx (e.g. invalid model). Not retried."""


class GeminiRateLimited(GeminiError):
    """429 persisted through all bounded attempts."""


class GeminiUnavailable(GeminiError):
    """5xx/network failure persisted through all bounded attempts."""


class GeminiBadResponse(GeminiError):
    """200 with malformed/empty content. Not retried as-is."""


@dataclass(frozen=True)
class GeminiConfig:
    enabled: bool = False
    provider: str = ""
    # repr=False: the key must never appear in logs or tracebacks via repr.
    api_key: str | None = field(default=None, repr=False)
    model: str = ""
    timeout_seconds: float = 30.0
    max_output_tokens: int = 1024
    temperature: float = 0.2

    def __post_init__(self) -> None:
        # Clamp to sane bounds instead of failing startup: a mistyped
        # knob degrades to safe defaults, never to unbounded calls.
        object.__setattr__(
            self, "timeout_seconds",
            min(max(float(self.timeout_seconds or 30.0), 1.0), 120.0))
        object.__setattr__(
            self, "max_output_tokens",
            min(max(int(self.max_output_tokens or 1024), 1), 8192))
        object.__setattr__(
            self, "temperature",
            min(max(float(self.temperature), 0.0), 2.0))

    @property
    def is_gemini(self) -> bool:
        return (self.provider or "").strip().lower() == PROVIDER_NAME

    @property
    def has_key(self) -> bool:
        return bool((self.api_key or "").strip())

    @property
    def has_model(self) -> bool:
        return bool((self.model or "").strip())

    @property
    def ready(self) -> bool:
        return bool(self.enabled and self.is_gemini and self.has_key and self.has_model)

    def status(self) -> dict:
        """Safe configuration status: names/booleans only, never values."""
        return {
            "provider": PROVIDER_NAME,
            "enabled": bool(self.enabled),
            "configured": bool(self.enabled and self.has_key and self.has_model),
            "ready": self.ready,
            "model": (self.model or "").strip() or None,
        }


def config_from_settings(settings) -> GeminiConfig:
    return GeminiConfig(
        enabled=bool(getattr(settings, "llm_enabled", False)),
        provider=str(getattr(settings, "llm_provider", "") or ""),
        api_key=getattr(settings, "gemini_api_key", None),
        model=str(getattr(settings, "gemini_model", "") or ""),
        timeout_seconds=float(getattr(settings, "gemini_timeout_seconds", 30.0) or 30.0),
        max_output_tokens=int(getattr(settings, "gemini_max_output_tokens", 1024) or 1024),
        temperature=float(getattr(settings, "gemini_temperature", 0.2)),
    )


@dataclass(frozen=True)
class GeminiResult:
    text: str
    model: str
    attempts: int
    usage: dict = field(default_factory=dict)


def _urllib_transport(url: str, headers: dict, body: bytes,
                      timeout: float) -> tuple[int, dict, bytes]:
    request = urllib.request.Request(
        url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, dict(response.headers), response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers or {}), exc.read() or b""


def _sanitize(text: str, api_key: str | None) -> str:
    cleaned = str(text or "")
    if api_key:
        cleaned = cleaned.replace(api_key, "[redacted]")
    return cleaned[:300]


def _bounded_history(history: list[dict] | None) -> list[dict]:
    if not history:
        return []
    turns = []
    for turn in history[-_MAX_HISTORY_TURNS:]:
        role = str((turn or {}).get("role") or "")
        text = str((turn or {}).get("text") or "")[:_MAX_HISTORY_TEXT_CHARS]
        if role in ("user", "model") and text.strip():
            turns.append({"role": role, "parts": [{"text": text}]})
    return turns


class GeminiProvider:
    """Synchronous Gemini REST client with bounded transient retries."""

    provider_name = PROVIDER_NAME

    def __init__(self, config: GeminiConfig, transport: Transport | None = None,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self._config = config
        self._transport = transport or _urllib_transport
        self._sleep = sleep

    @property
    def config(self) -> GeminiConfig:
        return self._config

    def status(self) -> dict:
        return self._config.status()

    @property
    def ready(self) -> bool:
        return self._config.ready

    def _build_body(self, system_instruction: str, user_text: str,
                    history: list[dict] | None) -> bytes:
        contents = _bounded_history(history)
        contents.append({"role": "user", "parts": [{"text": user_text}]})
        payload: dict = {
            "contents": contents,
            "generationConfig": {
                "maxOutputTokens": self._config.max_output_tokens,
                "temperature": self._config.temperature,
            },
        }
        if system_instruction:
            payload["systemInstruction"] = {
                "parts": [{"text": system_instruction}]}
        return json.dumps(payload).encode("utf-8")

    def _error_message(self, body: bytes) -> str:
        try:
            parsed = json.loads(body.decode("utf-8", errors="replace"))
            message = ((parsed.get("error") or {}).get("message") or "")
        except Exception:
            message = ""
        return _sanitize(message, self._config.api_key)

    def generate(self, system_instruction: str, user_text: str,
                 history: list[dict] | None = None) -> GeminiResult:
        config = self._config
        if not config.ready:
            raise GeminiNotConfigured(
                "Gemini provider is not configured (enabled/key/model)")
        url = ENDPOINT_TEMPLATE.format(model=config.model.strip())
        headers = {
            "Content-Type": "application/json",
            "X-goog-api-key": (config.api_key or "").strip(),
        }
        body = self._build_body(system_instruction, user_text, history)

        last_error: GeminiError | None = None
        for attempt in range(1, _MAX_ATTEMPTS + 1):
            try:
                status, _resp_headers, resp_body = self._transport(
                    url, headers, body, config.timeout_seconds)
            except Exception as exc:  # timeout / connection / DNS: transient
                last_error = GeminiUnavailable(
                    f"Gemini transport failed ({type(exc).__name__})")
                logger.warning("gemini attempt=%d transport_error=%s",
                               attempt, type(exc).__name__)
                if attempt < _MAX_ATTEMPTS:
                    self._sleep(0.25 * attempt)
                    continue
                break

            if status == 200:
                return self._parse_success(resp_body, attempt)
            if status in (401, 403):
                err = GeminiAuthError("Gemini authentication failed")
                err.provider_status = status
                logger.warning("gemini attempt=%d auth_failed status=%d",
                               attempt, status)
                raise err
            if status == 429:
                last_error = GeminiRateLimited("Gemini rate limited (429)")
                last_error.provider_status = status
            elif status in _RETRYABLE_STATUSES:
                last_error = GeminiUnavailable(
                    f"Gemini unavailable (HTTP {status})")
                last_error.provider_status = status
            elif 400 <= status < 500:
                err = GeminiRequestError(
                    f"Gemini request rejected (HTTP {status})")
                err.provider_status = status
                detail = self._error_message(resp_body)
                logger.warning("gemini attempt=%d request_rejected status=%d %s",
                               attempt, status, detail)
                raise err
            else:
                last_error = GeminiUnavailable(f"Gemini HTTP {status}")
                last_error.provider_status = status
            logger.warning("gemini attempt=%d failed status=%d",
                           attempt, status)
            if attempt < _MAX_ATTEMPTS:
                self._sleep(0.25 * attempt)
        raise last_error or GeminiUnavailable("Gemini unavailable")

    def _parse_success(self, body: bytes, attempt: int) -> GeminiResult:
        try:
            parsed = json.loads(body.decode("utf-8", errors="replace"))
        except Exception:
            raise GeminiBadResponse("Gemini returned malformed JSON") from None
        if not isinstance(parsed, dict):
            raise GeminiBadResponse("Gemini returned malformed JSON")
        feedback = parsed.get("promptFeedback") or {}
        if feedback.get("blockReason"):
            raise GeminiBadResponse("Gemini blocked the prompt")
        candidates = parsed.get("candidates") or []
        if not candidates:
            raise GeminiBadResponse("Gemini returned no candidates")
        content = (candidates[0] or {}).get("content") or {}
        parts = content.get("parts") or []
        texts = [str(p.get("text") or "") for p in parts
                 if isinstance(p, dict) and p.get("text")]
        text = "".join(texts).strip()
        if not text:
            raise GeminiBadResponse("Gemini returned empty text")
        usage_raw = parsed.get("usageMetadata") or {}
        usage = {
            key: int(usage_raw[key])
            for key in ("promptTokenCount", "candidatesTokenCount", "totalTokenCount")
            if isinstance(usage_raw.get(key), int)
        }
        logger.debug("gemini attempt=%d ok prompt_tokens=%s output_tokens=%s",
                     attempt, usage.get("promptTokenCount"),
                     usage.get("candidatesTokenCount"))
        return GeminiResult(
            text=text,
            model=str(parsed.get("modelVersion") or self._config.model),
            attempts=attempt,
            usage=usage,
        )


def provider_from_settings(settings) -> GeminiProvider:
    return GeminiProvider(config_from_settings(settings))
