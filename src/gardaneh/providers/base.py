"""Provider contract shared by every adapter."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence

ROLES = ("system", "user", "assistant", "tool")


@dataclass(frozen=True)
class ChatMessage:
    role: str
    content: str

    def as_dict(self) -> Dict[str, str]:
        return {"role": self.role, "content": self.content}


@dataclass(frozen=True)
class ChatResult:
    model: str
    text: str
    usage: Optional[Dict[str, Any]] = None
    raw: Optional[Dict[str, Any]] = None
    tool_calls: Sequence[Mapping[str, Any]] = field(default_factory=tuple)
    via: Optional[str] = None


@dataclass(frozen=True)
class ProviderInfo:
    type: str
    models: List[str]
    detail: Dict[str, Any] = field(default_factory=dict)


class Provider(ABC):
    """Base class for chat providers.

    Subclasses receive ``options`` (from ``provider.options`` in the instance
    config) and ``session`` (the contents of ``session.json``). Neither value
    is ever written back to disk by the provider itself.
    """

    provider_type = "unknown"

    def __init__(
        self,
        options: Mapping[str, Any],
        session: Mapping[str, Any],
        context: Optional[Mapping[str, Any]] = None,
    ) -> None:
        self.options: Dict[str, Any] = dict(options or {})
        self.session: Dict[str, Any] = dict(session or {})
        self.context: Dict[str, Any] = dict(context or {})

    @property
    def state_dir(self) -> Optional[Path]:
        """Directory this instance may use for its own runtime state."""
        value = self.context.get("state_dir")
        return Path(str(value)) if value else None

    # -- capability -----------------------------------------------------
    @abstractmethod
    def list_models(self) -> List[str]:
        """Return the model identifiers this provider can serve."""

    @abstractmethod
    def chat(
        self,
        model: str,
        messages: Sequence[ChatMessage],
        *,
        temperature: float = 0.2,
        max_tokens: Optional[int] = None,
    ) -> ChatResult:
        """Run one completion and return a normalised result."""

    def describe(self) -> ProviderInfo:
        return ProviderInfo(type=self.provider_type, models=self.list_models())

    def ready(self) -> bool:
        """Return whether the provider can serve requests right now."""
        return True

    def probe(self) -> bool:
        """Return a cheap health verdict without spending a chat call.

        The default performs no I/O at all; adapters that can afford a small
        request override this and opt in explicitly.
        """
        return self.ready()

    def close(self) -> None:
        """Release any resources held by the provider."""
        return None

    # -- helpers -----------------------------------------------------
    def _timeout(self, default: float = 30.0) -> float:
        value = self.options.get("timeout_seconds", default)
        try:
            timeout = float(value)
        except (TypeError, ValueError):
            return default
        return max(0.5, min(timeout, 600.0))

    @staticmethod
    def _last_user_message(messages: Sequence[ChatMessage]) -> str:
        for message in reversed(list(messages)):
            if message.role == "user":
                return message.content
        return messages[-1].content if messages else ""
