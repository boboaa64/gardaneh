"""OpenAI-compatible request parsing and response construction.

Keeping the wire format in one module means the HTTP layer stays a thin
router and the validation rules are unit-testable on their own.
"""

from __future__ import annotations

import time
import uuid
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from .errors import InvalidRequest
from .providers.base import ROLES, ChatMessage

MAX_MESSAGES = 128
MAX_MESSAGE_CHARS = 200_000
MAX_TOTAL_CHARS = 400_000
MIN_TEMPERATURE = 0.0
MAX_TEMPERATURE = 2.0
MAX_TOKENS_CEILING = 32_768


def new_request_id() -> str:
    """Return a fresh, opaque completion identifier."""
    return "chatcmpl-" + uuid.uuid4().hex


def parse_chat_request(payload: Any) -> Tuple[str, List[ChatMessage], float, Optional[int]]:
    """Validate and normalise a chat-completions request body."""
    if not isinstance(payload, dict):
        raise InvalidRequest("request body must be a JSON object")

    model = payload.get("model", "")
    if model is None:
        model = ""
    if not isinstance(model, str):
        raise InvalidRequest("'model' must be a string when present")

    messages = payload.get("messages")
    if not isinstance(messages, list) or not messages:
        raise InvalidRequest("'messages' must be a non-empty array")
    if len(messages) > MAX_MESSAGES:
        raise InvalidRequest(
            "'messages' exceeds the {} entry limit".format(MAX_MESSAGES)
        )

    parsed: List[ChatMessage] = []
    total = 0
    for index, item in enumerate(messages):
        if not isinstance(item, dict):
            raise InvalidRequest("messages[{}] must be an object".format(index))
        role = item.get("role")
        if role not in ROLES:
            raise InvalidRequest(
                "messages[{}].role must be one of {}".format(index, ", ".join(ROLES))
            )
        content = _flatten_content(item.get("content"), index)
        if len(content) > MAX_MESSAGE_CHARS:
            raise InvalidRequest(
                "messages[{}] exceeds the per-message size limit".format(index)
            )
        total += len(content)
        parsed.append(ChatMessage(role=str(role), content=content))

    if total > MAX_TOTAL_CHARS:
        raise InvalidRequest("conversation exceeds the total size limit")

    temperature = payload.get("temperature", 0.2)
    if isinstance(temperature, bool) or not isinstance(temperature, (int, float)):
        raise InvalidRequest("'temperature' must be a number")
    temperature = float(temperature)
    if not MIN_TEMPERATURE <= temperature <= MAX_TEMPERATURE:
        raise InvalidRequest(
            "'temperature' must be between {} and {}".format(MIN_TEMPERATURE, MAX_TEMPERATURE)
        )

    max_tokens = payload.get("max_tokens")
    if max_tokens is not None:
        if isinstance(max_tokens, bool) or not isinstance(max_tokens, int):
            raise InvalidRequest("'max_tokens' must be an integer")
        if not 1 <= max_tokens <= MAX_TOKENS_CEILING:
            raise InvalidRequest(
                "'max_tokens' must be between 1 and {}".format(MAX_TOKENS_CEILING)
            )

    return model.strip(), parsed, temperature, max_tokens


def models_payload(models: Sequence[str], *, provider_type: str) -> Dict[str, Any]:
    """Return an OpenAI-compatible ``/v1/models`` document."""
    return {
        "object": "list",
        "data": [
            {"id": str(model), "object": "model", "owned_by": provider_type}
            for model in models
        ],
    }


def completion_payload(
    *,
    model: str,
    text: str,
    request_id: str,
    provider_type: str,
    usage: Optional[Dict[str, Any]] = None,
    created: Optional[int] = None,
    routed_via: Optional[str] = None,
    tool_calls: Optional[Sequence[Mapping[str, Any]]] = None,
) -> Dict[str, Any]:
    """Return an OpenAI-compatible ``chat.completion`` document."""
    payload = {
        "id": request_id,
        "object": "chat.completion",
        "created": int(created if created is not None else time.time()),
        "model": model,
        "system_fingerprint": provider_type,
        "choices": [
            {
                "index": 0,
                "message": {
                    "role": "assistant",
                    "content": text,
                    **({"tool_calls": list(tool_calls)} if tool_calls else {}),
                },
                "finish_reason": "tool_calls" if tool_calls else "stop",
            }
        ],
        "usage": usage or {},
    }
    if routed_via:
        payload["x_gardaneh_service"] = routed_via
    return payload


def _flatten_content(content: Any, index: int) -> str:
    """Accept both a plain string and a list of ``{"type": "text"}`` parts."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        chunks: List[str] = []
        for part in content:
            if isinstance(part, dict) and part.get("type") == "text" and isinstance(
                part.get("text"), str
            ):
                chunks.append(part["text"])
        return "\n".join(chunks)
    raise InvalidRequest(
        "messages[{}].content must be a string or an array of text parts".format(index)
    )
