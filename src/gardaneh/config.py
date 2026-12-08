"""Instance configuration schema, loading and validation.

Configuration lives in exactly one file per instance: ``config.json`` inside
that instance's directory. Validation is strict by design — unknown keys are
rejected rather than silently ignored, so a typo in a config file surfaces
immediately instead of at the first request.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence

from .errors import ConfigError
from .paths import ensure_private_dir, read_json_file, write_json_file

SCHEMA_VERSION = 1
CONFIG_FILENAME = "config.json"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT_RANGE = (8800, 8900)
MIN_PORT = 1024
MAX_PORT = 65535
DEFAULT_REQUEST_TIMEOUT_SECONDS = 30.0
MIN_REQUEST_TIMEOUT_SECONDS = 1.0
MAX_REQUEST_TIMEOUT_SECONDS = 600.0
DEFAULT_MAX_BODY_BYTES = 1_048_576
MIN_MAX_BODY_BYTES = 1024
MAX_MAX_BODY_BYTES = 33_554_432
LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")
LOCAL_HOSTS = ("127.0.0.1", "::1", "localhost")
SAFE_FILENAME_CHARS = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-")

INSTANCE_NAME_PATTERN = r"^[a-z0-9][a-z0-9._-]{0,31}$"


@dataclass(frozen=True)
class ServerConfig:
    host: str = DEFAULT_HOST
    port: int = DEFAULT_PORT_RANGE[0]
    request_timeout_seconds: float = DEFAULT_REQUEST_TIMEOUT_SECONDS
    max_body_bytes: int = DEFAULT_MAX_BODY_BYTES
    allow_remote: bool = False


@dataclass(frozen=True)
class AuthConfig:
    enabled: bool = True
    tokens_file: str = "tokens.json"


@dataclass(frozen=True)
class ProviderConfig:
    type: str = "mock"
    options: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class LoggingConfig:
    level: str = "INFO"
    file: str = "state/gateway.log"


@dataclass(frozen=True)
class Config:
    instance: str
    server: ServerConfig = field(default_factory=ServerConfig)
    auth: AuthConfig = field(default_factory=AuthConfig)
    provider: ProviderConfig = field(default_factory=ProviderConfig)
    logging: LoggingConfig = field(default_factory=LoggingConfig)
    version: int = SCHEMA_VERSION

    @property
    def address(self) -> str:
        return "{}:{}".format(self.server.host, self.server.port)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "version": self.version,
            "instance": self.instance,
            "server": {
                "host": self.server.host,
                "port": self.server.port,
                "request_timeout_seconds": self.server.request_timeout_seconds,
                "max_body_bytes": self.server.max_body_bytes,
                "allow_remote": self.server.allow_remote,
            },
            "auth": {
                "enabled": self.auth.enabled,
                "tokens_file": self.auth.tokens_file,
            },
            "provider": {
                "type": self.provider.type,
                "options": dict(self.provider.options),
            },
            "logging": {
                "level": self.logging.level,
                "file": self.logging.file,
            },
        }


def default_config(instance: str, *, host: str = DEFAULT_HOST, port: int, provider: str = "mock",
                   allow_remote: bool = False, provider_options: Optional[Mapping[str, Any]] = None) -> Config:
    """Build a validated default configuration for a new instance."""
    return Config(
        instance=instance,
        server=ServerConfig(host=host, port=int(port), allow_remote=bool(allow_remote)),
        auth=AuthConfig(),
        provider=ProviderConfig(type=provider, options=dict(provider_options or {})),
        logging=LoggingConfig(),
    )


def load_config(path: Path) -> Config:
    """Read and validate a config file, raising :class:`ConfigError` on any problem."""
    raw = read_json_file(Path(path))
    if not isinstance(raw, dict):
        raise ConfigError("{} must contain a JSON object".format(Path(path).name))
    return parse_config(raw, source=Path(path).name)


def save_config(path: Path, config: Config) -> None:
    write_json_file(Path(path), config.to_dict(), mode=0o644)


def parse_config(raw: Mapping[str, Any], *, source: str = "config") -> Config:
    """Validate an already-decoded mapping and return a :class:`Config`."""
    problems: List[str] = []

    version = raw.get("version", SCHEMA_VERSION)
    if not isinstance(version, int) or isinstance(version, bool) or version != SCHEMA_VERSION:
        problems.append("version must be the integer {}".format(SCHEMA_VERSION))

    instance = raw.get("instance")
    if not isinstance(instance, str) or not instance:
        problems.append("instance must be a non-empty string")
        instance = "invalid"

    server_raw = _mapping(raw.get("server", {}), "server", problems)
    auth_raw = _mapping(raw.get("auth", {}), "auth", problems)
    provider_raw = _mapping(raw.get("provider", {}), "provider", problems)
    logging_raw = _mapping(raw.get("logging", {}), "logging", problems)

    host = _string(server_raw.get("host", DEFAULT_HOST), "server.host", problems) or DEFAULT_HOST
    port = _int(server_raw.get("port", DEFAULT_PORT_RANGE[0]), "server.port", problems,
                minimum=MIN_PORT, maximum=MAX_PORT)
    timeout = _number(
        server_raw.get("request_timeout_seconds", DEFAULT_REQUEST_TIMEOUT_SECONDS),
        "server.request_timeout_seconds", problems,
        minimum=MIN_REQUEST_TIMEOUT_SECONDS, maximum=MAX_REQUEST_TIMEOUT_SECONDS,
    )
    max_body = _int(
        server_raw.get("max_body_bytes", DEFAULT_MAX_BODY_BYTES),
        "server.max_body_bytes", problems,
        minimum=MIN_MAX_BODY_BYTES, maximum=MAX_MAX_BODY_BYTES,
    )
    allow_remote = _bool(server_raw.get("allow_remote", False), "server.allow_remote", problems)

    auth_enabled = _bool(auth_raw.get("enabled", True), "auth.enabled", problems)
    tokens_file = _string(auth_raw.get("tokens_file", "tokens.json"), "auth.tokens_file", problems) \
        or "tokens.json"

    provider_type = _string(provider_raw.get("type", "mock"), "provider.type", problems) or "mock"
    provider_options = provider_raw.get("options", {})
    if not isinstance(provider_options, dict):
        problems.append("provider.options must be an object")

    log_level = _string(logging_raw.get("level", "INFO"), "logging.level", problems) or "INFO"
    log_file = _string(logging_raw.get("file", "state/gateway.log"), "logging.file", problems) \
        or "state/gateway.log"

    _reject_unknown(raw, ("version", "instance", "server", "auth", "provider", "logging"), "", problems)
    _reject_unknown(server_raw, ("host", "port", "request_timeout_seconds", "max_body_bytes",
                                 "allow_remote"), "server", problems)
    _reject_unknown(auth_raw, ("enabled", "tokens_file"), "auth", problems)
    _reject_unknown(provider_raw, ("type", "options"), "provider", problems)
    _reject_unknown(logging_raw, ("level", "file"), "logging", problems)

    if not _is_safe_filename(tokens_file):
        problems.append("auth.tokens_file must be a plain file name without path separators")
    if not _is_safe_relative_path(log_file):
        problems.append("logging.file must be a relative path inside the instance directory")
    if log_level.upper() not in LOG_LEVELS:
        problems.append("logging.level must be one of {}".format(", ".join(LOG_LEVELS)))
    if _looks_remote(host, allow_remote):
        problems.append(
            "server.host {} is not a loopback address; set server.allow_remote=true to accept "
            "exposure on the network".format(host)
        )

    if problems:
        raise ConfigError(
            "{}: {}".format(source, "; ".join(problems)),
            detail={"problems": list(problems)},
        )

    return Config(
        instance=instance,
        version=SCHEMA_VERSION,
        server=ServerConfig(
            host=str(host),
            port=int(port),
            request_timeout_seconds=float(timeout),
            max_body_bytes=int(max_body),
            allow_remote=bool(allow_remote),
        ),
        auth=AuthConfig(enabled=bool(auth_enabled), tokens_file=str(tokens_file)),
        provider=ProviderConfig(type=str(provider_type).lower(), options=dict(provider_options)),
        logging=LoggingConfig(level=str(log_level).upper(), file=str(log_file)),
    )


def _looks_remote(host: str, allow_remote: bool) -> bool:
    return bool(host) and host not in LOCAL_HOSTS and not allow_remote


def _is_safe_filename(name: str) -> bool:
    return bool(name) and set(name) <= SAFE_FILENAME_CHARS and "/" not in name and "\\" not in name \
        and name not in (".", "..")


def _is_safe_relative_path(value: str) -> bool:
    if not value or value.startswith("/") or "\\" in value:
        return False
    parts = [part for part in value.split("/") if part]
    if not parts:
        return False
    return all(part not in (".", "..") and _is_safe_filename(part) for part in parts)


def _mapping(value: Any, key: str, problems: List[str]) -> Dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        problems.append("{} must be an object".format(key))
        return {}
    return dict(value)


def _string(value: Any, key: str, problems: List[str]) -> Optional[str]:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        problems.append("{} must be a non-empty string".format(key))
        return None
    return value.strip()


def _bool(value: Any, key: str, problems: List[str]) -> bool:
    if isinstance(value, bool):
        return value
    problems.append("{} must be true or false".format(key))
    return False


def _int(value: Any, key: str, problems: List[str], *, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        problems.append("{} must be an integer".format(key))
        return minimum
    if not minimum <= value <= maximum:
        problems.append("{} must be between {} and {}".format(key, minimum, maximum))
        return minimum
    return value


def _number(value: Any, key: str, problems: List[str], *, minimum: float, maximum: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        problems.append("{} must be a number".format(key))
        return minimum
    if not minimum <= float(value) <= maximum:
        problems.append("{} must be between {} and {}".format(key, minimum, maximum))
        return minimum
    return float(value)


def _reject_unknown(
    mapping: Mapping[str, Any],
    allowed: Sequence[str],
    prefix: str,
    problems: List[str],
) -> None:
    for key in mapping:
        if key not in allowed:
            problems.append("unknown key '{}'".format("{}.{}".format(prefix, key) if prefix else key))
