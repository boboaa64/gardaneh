"""The gateway service: one bound instance, its provider and its credentials."""

from __future__ import annotations

import hmac
import logging
from typing import Any, Dict, List, Optional

from .api import completion_payload, new_request_id, parse_chat_request
from .errors import GatewayError, InvalidRequest
from .instances import Instance, load_tokens, read_session
from .providers.base import Provider
from .providers.registry import create_provider
from .secrets import active_records, verify_token

LOGGER_NAME = "gardaneh"
BEARER_PREFIX = "bearer "


class GatewayService:
    """Holds everything one instance needs to answer a request."""

    def __init__(self, instance: Instance, logger: Optional[logging.Logger] = None) -> None:
        self.instance = instance
        self.config = instance.config
        self.session: Dict[str, Any] = read_session(instance)
        self.token_store: Dict[str, Any] = load_tokens(instance)
        self.logger = logger or logging.getLogger(LOGGER_NAME)

        self.provider: Provider = create_provider(
            self.config.provider.type,
            self.config.provider.options,
            self.session,
            {"state_dir": str(instance.state_dir), "instance": instance.name},
        )

    # -- identity ------------------------------------------------------
    @property
    def name(self) -> str:
        return self.instance.name

    @property
    def auth_enabled(self) -> bool:
        return bool(self.config.auth.enabled)

    def authenticate(self, authorization_header: Optional[str]) -> bool:
        """Return whether the presented header carries an active token."""
        if not self.auth_enabled:
            return True
        if not authorization_header:
            return False
        header = authorization_header.strip()
        if header.lower().startswith(BEARER_PREFIX):
            presented = header[len(BEARER_PREFIX):].strip()
        else:
            presented = header
        if not presented:
            return False
        return verify_token(presented, active_records(self.token_store))

    # -- capability ----------------------------------------------------
    def info(self) -> Dict[str, Any]:
        return {
            "instance": self.name,
            "host": self.config.server.host,
            "port": self.config.server.port,
            "provider": self.config.provider.type,
            "models": self.models(),
            "auth_enabled": self.auth_enabled,
            "active_tokens": len(active_records(self.token_store)),
        }

    def models(self) -> List[str]:
        return list(self.provider.list_models())

    def default_model(self) -> Optional[str]:
        models = self.models()
        return models[0] if models else None

    def ready(self) -> bool:
        return self.provider.ready()

    def start_background(self) -> None:
        """Start any long-lived helper the provider needs (chain health loop)."""
        starter = getattr(self.provider, "start_health_loop", None)
        if callable(starter):
            starter()

    def status(self) -> Dict[str, Any]:
        """Return the live routing snapshot of this instance."""
        detail: Dict[str, Any] = {}
        status_hook = getattr(self.provider, "status", None)
        if callable(status_hook):
            try:
                detail = dict(status_hook())
            except Exception:  # pragma: no cover - status must never break a request
                detail = {}
        if not detail:
            detail = {
                "provider": self.config.provider.type,
                "active_service": self.config.provider.type,
                "services": [
                    {
                        "name": self.config.provider.type,
                        "type": self.config.provider.type,
                        "healthy": self.provider.ready(),
                        "cooldown_remaining_seconds": 0.0,
                        "failures": 0,
                        "successes": 0,
                        "last_error": "",
                        "last_probe_ok": None,
                        "last_probe_age_seconds": None,
                    }
                ],
                "updated_at": _utc_now(),
            }
        snapshot = {
            "instance": self.name,
            "host": self.config.server.host,
            "port": self.config.server.port,
            "auth_enabled": self.auth_enabled,
        }
        snapshot.update(detail)
        return snapshot

    # -- work ----------------------------------------------------------
    def chat(self, payload: Any) -> Dict[str, Any]:
        """Validate a request, run one completion and shape the response."""
        model, messages, temperature, max_tokens = parse_chat_request(payload)
        if not model:
            fallback = self.default_model()
            if not fallback:
                raise InvalidRequest("no model was requested and the provider offers none")
            model = fallback
        request_id = new_request_id()
        result = self.provider.chat(
            model,
            messages,
            temperature=temperature,
            max_tokens=max_tokens,
        )
        self.logger.info(
            "completion instance=%s provider=%s model=%s messages=%d",
            self.name,
            self.config.provider.type,
            result.model,
            len(messages),
        )
        return completion_payload(
            model=result.model,
            text=result.text,
            request_id=request_id,
            provider_type=self.config.provider.type,
            usage=result.usage,
            routed_via=result.via,
            tool_calls=result.tool_calls or None,
        )

    def close(self) -> None:
        try:
            self.provider.close()
        except GatewayError:
            self.logger.warning("provider shutdown reported an error", exc_info=True)


def _utc_now() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def constant_time_equals(left: str, right: str) -> bool:
    """Expose the comparison primitive the tests rely on."""
    return hmac.compare_digest(left.encode("utf-8"), right.encode("utf-8"))
