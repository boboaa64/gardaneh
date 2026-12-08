"""Built-in offline provider for fallback and tool-call testing.

The mock provider needs no account, no network and no credential, yet it can
misbehave on purpose: it fails a configurable number of times, fails forever,
adds latency, or answers with a tool call. That makes the chain's failover,
cooldown and recovery paths testable end to end inside CI.

Options (all optional)::

    models            list of model ids to advertise (default mock-small, mock-large)
    fail_times        number of leading chat calls that fail (default 0)
    always_fail       keep failing every call and every probe (default false)
    error_kind        label used in simulated failures (provider_error, rate_limited, timeout)
    latency_ms        artificial delay per call, clamped to 5000 ms (default 0)
    tool_call         {"name": ..., "arguments": {...}} answered with a tool call
    prefix            text prefix for the echoed answer (default [mock])
"""

from __future__ import annotations

import hashlib
import json
import time
from typing import Any, Dict, List, Mapping, Optional, Sequence

from ..errors import ProviderError
from .base import ChatMessage, ChatResult, Provider, ProviderInfo

DEFAULT_MODELS = ("mock-small", "mock-large")
ERROR_KINDS = ("provider_error", "rate_limited", "timeout")
MAX_LATENCY_MS = 5000
MAX_FAIL_TIMES = 1000


class MockProvider(Provider):
    """Deterministic, scriptable, offline provider."""

    provider_type = "mock"

    def __init__(
        self,
        options: Mapping[str, Any],
        session: Mapping[str, Any],
        context: Optional[Mapping[str, Any]] = None,
    ) -> None:
        super().__init__(options, session, context)
        self._chat_calls = 0
        self._probe_calls = 0
        self.fail_times = self._bounded_int("fail_times", 0, MAX_FAIL_TIMES)
        self.always_fail = bool(self.options.get("always_fail", False))
        self.error_kind = str(self.options.get("error_kind", ERROR_KINDS[0])).strip() or ERROR_KINDS[0]
        if self.error_kind not in ERROR_KINDS:
            raise ProviderError(
                "provider.options.error_kind must be one of {}".format(", ".join(ERROR_KINDS))
            )
        self.latency_ms = self._bounded_int("latency_ms", 0, MAX_LATENCY_MS)
        self.prefix = str(self.options.get("prefix", "[mock]"))
        tool_call = self.options.get("tool_call")
        if tool_call is not None and not isinstance(tool_call, dict):
            raise ProviderError("provider.options.tool_call must be an object")
        self.tool_call_template: Dict[str, Any] = dict(tool_call or {})

    # -- capability ----------------------------------------------------
    def list_models(self) -> List[str]:
        configured = self.options.get("models")
        if isinstance(configured, list) and configured:
            return [str(item) for item in configured]
        return list(DEFAULT_MODELS)

    def describe(self) -> ProviderInfo:
        return ProviderInfo(
            type=self.provider_type,
            models=self.list_models(),
            detail={
                "chat_calls": self._chat_calls,
                "fail_times": self.fail_times,
                "always_fail": self.always_fail,
                "tool_call": bool(self.tool_call_template),
            },
        )

    def probe(self) -> bool:
        """Report health without spending a chat call."""
        self._probe_calls += 1
        if self.always_fail:
            return False
        return self._chat_calls >= self.fail_times

    def ready(self) -> bool:
        return not self.always_fail

    def chat(
        self,
        model: str,
        messages: Sequence[ChatMessage],
        *,
        temperature: float = 0.2,
        max_tokens: Optional[int] = None,
    ) -> ChatResult:
        self._chat_calls += 1
        if self.latency_ms:
            time.sleep(self.latency_ms / 1000.0)
        if self.always_fail or self._chat_calls <= self.fail_times:
            raise ProviderError(
                "simulated {} failure on call #{}".format(self.error_kind, self._chat_calls),
                detail={"kind": self.error_kind, "call": self._chat_calls},
            )

        models = self.list_models()
        if model not in models:
            raise ValueError(
                "unknown model {!r}; available: {}".format(model, ", ".join(models))
            )
        prompt = self._last_user_message(messages)
        digest = hashlib.sha256(prompt.encode("utf-8")).hexdigest()[:16]
        tool_calls: List[Dict[str, Any]] = []
        if self.tool_call_template:
            name = str(self.tool_call_template.get("name", "mock_tool"))
            arguments = self.tool_call_template.get("arguments", {})
            arguments_json = json.dumps(arguments, sort_keys=True, ensure_ascii=False)
            tool_calls.append(
                {
                    "id": "call_{}".format(digest),
                    "type": "function",
                    "function": {"name": name, "arguments": arguments_json},
                }
            )
            text = "{} requested tool {}({})".format(self.prefix, name, arguments_json)
        else:
            text = "{} {} (digest {}, {} message(s))".format(
                self.prefix, prompt, digest, len(messages)
            )
        return ChatResult(
            model=model,
            text=text,
            usage={
                "prompt_characters": sum(len(message.content) for message in messages),
                "completion_characters": len(text),
            },
            raw={
                "id": "mock-{}".format(digest),
                "object": "chat.completion",
                "created": int(time.time()),
                "model": model,
                "simulated": True,
            },
            tool_calls=tool_calls,
        )

    def _bounded_int(self, key: str, default: int, maximum: int) -> int:
        value = self.options.get(key, default)
        if isinstance(value, bool) or not isinstance(value, int):
            raise ProviderError("provider.options.{} must be an integer".format(key))
        if not 0 <= value <= maximum:
            raise ProviderError(
                "provider.options.{} must be between 0 and {}".format(key, maximum)
            )
        return int(value)
