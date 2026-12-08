"""Generic request-template provider for session-backed HTTP endpoints.

This adapter exists for the "local bridge" use case: an endpoint that is only
reachable with a browser/web session rather than an API key. The operator
supplies the endpoint, headers and body template through ``provider.options``,
and the session cookie or token through the instance's own ``session.json``.
Neither the endpoint nor the credential ships with this project.

Template placeholders (substituted literally, never evaluated)::

    {{model}}            selected model identifier
    {{prompt}}           the conversation rendered as plain text
    {{messages_json}}    the message list as a JSON array
    {{session.<key>}}    a value taken from session.json

Responses are read by walking ``response.text_path``, a dot-separated path
such as ``choices.0.message.content``.

Deployments are responsible for complying with the terms of service of the
endpoint they point this adapter at.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Mapping, Optional, Sequence

from ..errors import ConfigError, ProviderError
from .base import ChatMessage, ChatResult, Provider, ProviderInfo

PLACEHOLDER_RE = re.compile(r"\{\{\s*([a-zA-Z0-9_.]+)\s*\}\}")
MAX_DESCRIBED_CHARS = 300


class HttpTemplateProvider(Provider):
    provider_type = "http_template"

    def __init__(
        self,
        options: Mapping[str, Any],
        session: Mapping[str, Any],
        context: Optional[Mapping[str, Any]] = None,
    ) -> None:
        super().__init__(options, session, context)
        endpoint = str(self.options.get("endpoint", "")).strip()
        if not endpoint:
            raise ProviderError(
                "provider.options.endpoint is required for provider type 'http_template'"
            )
        parsed = urllib.parse.urlparse(endpoint)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ProviderError("provider.options.endpoint must be an absolute http(s) URL")
        self.endpoint = endpoint
        self.method = str(self.options.get("method", "POST")).upper()
        if self.method not in ("POST", "PUT"):
            raise ProviderError("provider.options.method must be POST or PUT")
        self.headers = self._as_mapping(self.options.get("headers", {}), "provider.options.headers")
        self.body_template = self.options.get("body", {})
        if not isinstance(self.body_template, dict):
            raise ProviderError("provider.options.body must be an object")
        self.text_path = str(self.options.get("text_path", "choices.0.message.content"))
        self.models = self._as_list(self.options.get("models", []))

    def list_models(self) -> List[str]:
        return list(self.models)

    def describe(self) -> ProviderInfo:
        return ProviderInfo(
            type=self.provider_type,
            models=list(self.models),
            detail={
                "endpoint_host": urllib.parse.urlparse(self.endpoint).netloc,
                "method": self.method,
            },
        )

    def chat(
        self,
        model: str,
        messages: Sequence[ChatMessage],
        *,
        temperature: float = 0.2,
        max_tokens: Optional[int] = None,
    ) -> ChatResult:
        context = self._context(model, messages, temperature, max_tokens)
        rendered_body = self._render(self.body_template, context)
        rendered_headers = self._render(self.headers, context)
        payload = self._request(
            rendered_body, {str(k): str(v) for k, v in rendered_headers.items()}
        )
        text = _walk(payload, self.text_path)
        if not isinstance(text, str):
            raise ProviderError(
                "response did not contain a string at {!r}".format(self.text_path),
                detail={"received": _describe_value(payload)},
            )
        return ChatResult(
            model=model,
            text=text,
            usage=payload.get("usage") if isinstance(payload.get("usage"), dict) else None,
            raw=payload,
        )

    # -- internals -----------------------------------------------------
    def _context(
        self,
        model: str,
        messages: Sequence[ChatMessage],
        temperature: float,
        max_tokens: Optional[int],
    ) -> Dict[str, Any]:
        prompt = "\n".join("{}: {}".format(m.role, m.content) for m in messages)
        return {
            "model": model,
            "prompt": prompt,
            "messages_json": json.dumps([m.as_dict() for m in messages], ensure_ascii=False),
            "temperature": temperature,
            "max_tokens": max_tokens,
            "session": dict(self.session),
        }

    def _render(self, template: Any, context: Mapping[str, Any]) -> Any:
        if isinstance(template, str):
            missing: List[str] = []

            def replace(match: "re.Match[str]") -> str:
                value = _lookup(context, match.group(1))
                if value is None:
                    missing.append(match.group(1))
                    return ""
                return str(value)

            rendered = PLACEHOLDER_RE.sub(replace, template)
            if missing:
                raise ConfigError(
                    "unknown placeholder(s): {}".format(", ".join(sorted(set(missing))))
                )
            return rendered
        if isinstance(template, dict):
            return {key: self._render(value, context) for key, value in template.items()}
        if isinstance(template, list):
            return [self._render(item, context) for item in template]
        return template

    def _request(self, body: Dict[str, Any], headers: Mapping[str, str]) -> Dict[str, Any]:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(self.endpoint, data=data, method=self.method)
        request.add_header("Content-Type", "application/json")
        request.add_header("Accept", "application/json")
        for key, value in headers.items():
            if value:
                request.add_header(key, value)
        try:
            with urllib.request.urlopen(request, timeout=self._timeout()) as response:
                raw = response.read()
        except urllib.error.HTTPError as exc:
            raise ProviderError(
                "endpoint returned HTTP {}".format(exc.code), detail={"status": exc.code}
            )
        except urllib.error.URLError as exc:
            raise ProviderError(
                "cannot reach the configured endpoint", detail={"reason": str(exc.reason)}
            )
        except OSError as exc:
            raise ProviderError("transport failure: {}".format(exc))
        try:
            decoded = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ProviderError("endpoint returned a non-JSON response")
        return decoded

    @staticmethod
    def _as_mapping(value: Any, key: str) -> Dict[str, Any]:
        if value is None:
            return {}
        if not isinstance(value, dict):
            raise ProviderError("{} must be an object".format(key))
        return dict(value)

    @staticmethod
    def _as_list(value: Any) -> List[str]:
        if isinstance(value, list):
            return [str(item) for item in value]
        return []


def _lookup(context: Mapping[str, Any], dotted: str) -> Any:
    current: Any = context
    for part in dotted.split("."):
        if isinstance(current, dict):
            if part not in current:
                return None
            current = current[part]
        elif isinstance(current, list) and part.isdigit():
            index = int(part)
            if index >= len(current):
                return None
            current = current[index]
        else:
            return None
    return current


def _walk(payload: Any, dotted: str) -> Any:
    current = payload
    for part in dotted.split("."):
        if isinstance(current, dict):
            current = current.get(part)
        elif isinstance(current, list) and part.isdigit():
            index = int(part)
            current = current[index] if index < len(current) else None
        else:
            return None
    return current


def _describe_value(payload: Any) -> str:
    try:
        text = json.dumps(payload, ensure_ascii=False)
    except (TypeError, ValueError):
        text = repr(payload)
    if len(text) > MAX_DESCRIBED_CHARS:
        return text[:MAX_DESCRIBED_CHARS] + "..."
    return text
