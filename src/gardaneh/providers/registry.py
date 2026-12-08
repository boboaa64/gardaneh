"""Provider factory: maps ``provider.type`` to a concrete adapter."""

from __future__ import annotations

from typing import Any, Dict, List, Mapping, Type

from ..errors import ConfigError
from .base import Provider
from .chain import ChainProvider
from .mock import MockProvider
from .http_template import HttpTemplateProvider
from .openai_compatible import OpenAICompatibleProvider

_REGISTRY: Dict[str, Type[Provider]] = {
    MockProvider.provider_type: MockProvider,
    OpenAICompatibleProvider.provider_type: OpenAICompatibleProvider,
    HttpTemplateProvider.provider_type: HttpTemplateProvider,
    ChainProvider.provider_type: ChainProvider,
}


def known_provider_types() -> List[str]:
    """Return the provider types this build understands."""
    return sorted(_REGISTRY.keys())


def create_provider(
    provider_type: str,
    options: Mapping[str, Any],
    session: Mapping[str, Any],
    context: Optional[Mapping[str, Any]] = None,
) -> Provider:
    """Instantiate a provider, raising :class:`ConfigError` for unknown types."""
    key = str(provider_type).strip().lower()
    factory = _REGISTRY.get(key)
    if factory is None:
        raise ConfigError(
            "unknown provider type {!r}; known types: {}".format(
                provider_type, ", ".join(known_provider_types())
            )
        )
    return factory(options, session, context)
