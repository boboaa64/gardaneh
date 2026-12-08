"""Adapter for any OpenAI-compatible chat endpoint.

Works with local runtimes and hosted services alike, as long as they expose
``POST {base_url}/chat/completions`` and ``GET {base_url}/models``. The
credential is resolved in this order:

1. ``api_key`` inside the instance's ``session.json``,
2. the environment variable named by ``options.api_key_env``.

Nothing else is read, and the credential is never logged or echoed back.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Mapping, Optional, Sequence

from ..errors import ProviderError
from .base import ChatMessage, ChatResult, Provider, ProviderInfo

MAX_ERROR_BODY_CHARS = 300
PROBE_TIMEOUT_SECONDS = 10.0


class OpenAICompatibleProvider(Provider):
    provider_type = "openai_compatible"

    def __init__(
        self,
        options: Mapping[str, Any],
        session: Mapping[str, Any],
        context: Optional[Mapping[str, Any]] = None,
    ) -> None:
        super().__init__(options, session, context)
        base_url = str(self.options.get("base_url", "")).strip()
        if not base_url:
            raise ProviderError(
                "provider.options.base_url is required for provider type 'openai_compatible'"
            )
        parsed = urllib.parse.urlparse(base_url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ProviderError("provider.options.base_url must be an absolute http(s) URL")
        self.base_url = base_url.rstrip("/")
        self._models = self._configured_models()

    def list_models(self) -> List[str]:
        if self._models:
            return list(self._models)
        try:
            payload = self._request("GET", "/models")
        except ProviderError:
            return []
        data = payload.get("data")
        if isinstance(data, list):
            return [
                str(item.get("id"))
                for item in data
                if isinstance(item, dict) and item.get("id")
            ]
        return []

    def probe(self) -> bool:
        """Send one bounded ``GET /models`` so parked members can rejoin."""
        try:
            self._request("GET", "/models", timeout=min(self._timeout(), PROBE_TIMEOUT_SECONDS))
        except (ProviderError, OSError):
            return False
        return True

    def describe(self) -> ProviderInfo:
        return ProviderInfo(
            type=self.provider_type,
            models=self.list_models(),
            detail={"base_url": self.base_url},
        )

    def chat(
        self,
        model: str,
        messages: Sequence[ChatMessage],
        *,
        temperature: float = 0.2,
        max_tokens: Optional[int] = None,
    ) -> ChatResult:
        body: Dict[str, Any] = {
            "model": model,
            "messages": [message.as_dict() for message in messages],
            "temperature": float(temperature),
        }
        if max_tokens is not None:
            body["max_tokens"] = int(max_tokens)
        payload = self._request("POST", "/chat/completions", body)
        choices = payload.get("choices")
        if not isinstance(choices, list) or not choices:
            raise ProviderError("upstream response contained no choices")
        first = choices[0] if isinstance(choices[0], dict) else {}
        message = first.get("message") if isinstance(first.get("message"), dict) else {}
        text = message.get("content")
        if not isinstance(text, str):
            text = first.get("text") if isinstance(first.get("text"), str) else ""
        usage = payload.get("usage") if isinstance(payload.get("usage"), dict) else None
        return ChatResult(
            model=str(payload.get("model") or model),
            text=text or "",
            usage=usage,
            raw=payload,
        )

    # -- internals -----------------------------------------------------
    def _configured_models(self) -> List[str]:
        configured = self.options.get("models")
        if isinstance(configured, list) and configured:
            return [str(item) for item in configured]
        return []

    def _api_key(self) -> Optional[str]:
        session_key = self.session.get("api_key")
        if isinstance(session_key, str) and session_key.strip():
            return session_key.strip()
        env_name = self.options.get("api_key_env")
        if isinstance(env_name, str) and env_name.strip():
            value = os.environ.get(env_name.strip())
            if value:
                return value.strip()
        return None

    def _request(
        self,
        method: str,
        path: str,
        body: Optional[Dict[str, Any]] = None,
        timeout: Optional[float] = None,
    ) -> Dict[str, Any]:
        url = self.base_url + path
        data = json.dumps(body).encode("utf-8") if body is not None else None
        request = urllib.request.Request(url, data=data, method=method)
        request.add_header("Accept", "application/json")
        if data is not None:
            request.add_header("Content-Type", "application/json")
        api_key = self._api_key()
        if api_key:
            request.add_header("Authorization", "Bearer {}".format(api_key))
        try:
            with urllib.request.urlopen(
                request, timeout=self._timeout() if timeout is None else timeout
            ) as response:
                payload = response.read()
        except urllib.error.HTTPError as exc:
            raise ProviderError(
                "upstream returned HTTP {}".format(exc.code),
                detail={"status": exc.code, "body": _truncate(_safe_read(exc))},
            )
        except urllib.error.URLError as exc:
            raise ProviderError(
                "cannot reach upstream at {}".format(self.base_url),
                detail={"reason": str(exc.reason)},
            )
        except OSError as exc:
            raise ProviderError(
                "transport failure talking to {!r}".format(self.base_url),
                detail={"reason": str(exc)},
            )
        try:
            decoded = json.loads(payload.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ProviderError("upstream returned a non-JSON response")
        if not isinstance(decoded, dict):
            raise ProviderError("upstream returned a JSON value that is not an object")
        return decoded


def _safe_read(err: urllib.error.HTTPError) -> str:
    try:
        return err.read().decode("utf-8", errors="replace")
    except OSError:
        return ""


def _truncate(text: str) -> str:
    text = text.strip()
    if len(text) > MAX_ERROR_BODY_CHARS:
        return text[:MAX_ERROR_BODY_CHARS] + "..."
    return text
