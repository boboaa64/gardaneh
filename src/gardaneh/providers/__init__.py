"""Chat provider adapters.

A provider turns the gateway's normalised chat request into whatever the
upstream service expects and returns a normalised :class:`ChatResult`. The
gateway core never imports a vendor SDK: every concrete adapter lives here and
is selected by ``provider.type`` in the instance config.
"""

from __future__ import annotations

from .chain import ChainProvider
from .base import ChatMessage, ChatResult, Provider, ProviderInfo
from .registry import create_provider, known_provider_types

__all__ = [
    "ChainProvider",
    "ChatMessage",
    "ChatResult",
    "Provider",
    "ProviderInfo",
    "create_provider",
    "known_provider_types",
]
