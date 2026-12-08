"""Typed exceptions carrying stable machine-readable codes.

Every failure the gateway can produce maps to one class here, so HTTP
handlers, the MCP handler and the CLI all report the same short identifier
for the same condition instead of inventing ad-hoc strings.
"""

from __future__ import annotations

from typing import Any, Dict, Optional


class GatewayError(Exception):
    """Base class for recoverable gateway failures."""

    code = "gateway_error"
    http_status = 500

    def __init__(self, message: str, *, detail: Optional[Dict[str, Any]] = None) -> None:
        super().__init__(message)
        self.message = message
        self.detail: Dict[str, Any] = dict(detail or {})

    def to_payload(self) -> Dict[str, Any]:
        """Return an OpenAI-compatible error envelope."""
        payload: Dict[str, Any] = {"message": self.message, "type": self.code}
        if self.detail:
            payload["detail"] = self.detail
        return {"error": payload}


class ConfigError(GatewayError):
    """A configuration file is missing, malformed or out of range."""

    code = "invalid_config"
    http_status = 400


class InvalidInstanceName(GatewayError):
    """An instance name does not match the allowlist pattern."""

    code = "invalid_instance_name"
    http_status = 400


class InstanceNotFound(GatewayError):
    """No instance directory exists for the requested name."""

    code = "instance_not_found"
    http_status = 404


class InstanceExists(GatewayError):
    """Creating an instance would overwrite an existing one."""

    code = "instance_exists"
    http_status = 409


class PortUnavailable(GatewayError):
    """No free port could be reserved for the instance."""

    code = "port_unavailable"
    http_status = 409


class AuthError(GatewayError):
    """The caller did not present a valid access token."""

    code = "unauthorized"
    http_status = 401


class InvalidRequest(GatewayError):
    """The request body is syntactically invalid or semantically out of range."""

    code = "invalid_request"
    http_status = 400


class RequestTooLarge(GatewayError):
    """The request body exceeds the configured size ceiling."""

    code = "request_too_large"
    http_status = 413


class NotFoundError(GatewayError):
    """The requested route does not exist."""

    code = "not_found"
    http_status = 404


class MethodNotAllowed(GatewayError):
    """The route exists but does not accept this HTTP method."""

    code = "method_not_allowed"
    http_status = 405


class ProviderError(GatewayError):
    """The upstream chat provider failed or returned an unusable payload."""

    code = "provider_error"
    http_status = 502
