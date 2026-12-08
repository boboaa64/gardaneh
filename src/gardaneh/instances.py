"""Instance registry: creation, lookup and enumeration.

An *instance* is a fully isolated profile. It owns:

* its own ``config.json`` (host, port, provider, logging),
* its own ``session.json`` (web/API session data, mode ``0600``),
* its own ``tokens.json`` (hashed client tokens, mode ``0600``),
* its own port, never shared with another instance of the same data root.

Creation is atomic per instance: nothing is written outside the instance's own
directory, and a partially created instance is removed on failure.
"""

from __future__ import annotations

import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .config import (
    Config,
    default_config,
    load_config,
    parse_config,
    save_config,
)
from .errors import (
    ConfigError,
    InstanceExists,
    InstanceNotFound,
    InvalidInstanceName,
    PortUnavailable,
)
from .paths import (
    PRIVATE_DIR_MODE,
    config_path,
    ensure_private_dir,
    ensure_public_dir,
    instance_dir,
    instances_root,
    log_path,
    pid_path,
    read_json_file,
    session_path,
    state_dir,
    tokens_path,
    write_private_json,
)
from .ports import DEFAULT_PORT_RANGE, find_available_port, is_port_available
from .secrets import active_records, load_token_store, new_token_record, save_token_store

INSTANCE_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,31}$")


@dataclass
class Instance:
    """A resolved instance plus every path that belongs to it."""

    name: str
    data_root: Path
    config: Config

    @property
    def directory(self) -> Path:
        return instance_dir(self.data_root, self.name)

    @property
    def config_file(self) -> Path:
        return config_path(self.data_root, self.name)

    @property
    def session_file(self) -> Path:
        return session_path(self.data_root, self.name)

    @property
    def tokens_file(self) -> Path:
        return tokens_path(self.data_root, self.name)

    @property
    def state_dir(self) -> Path:
        return state_dir(self.data_root, self.name)

    @property
    def log_file(self) -> Path:
        return log_path(self.data_root, self.name)

    @property
    def pid_file(self) -> Path:
        return pid_path(self.data_root, self.name)

    def reload(self) -> "Instance":
        return Instance(self.name, self.data_root, load_config(self.config_file))


@dataclass
class InstanceListing:
    """A compact, read-only summary used by ``list`` and ``doctor``."""

    name: str
    directory: Path
    port: Optional[int]
    provider: Optional[str]
    host: Optional[str]
    auth_enabled: Optional[bool]
    valid: bool
    error: Optional[str] = None

    def as_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "port": self.port,
            "provider": self.provider,
            "host": self.host,
            "auth_enabled": self.auth_enabled,
            "valid": self.valid,
            "error": self.error,
        }


def validate_instance_name(name: str) -> str:
    """Return the normalised name or raise :class:`InvalidInstanceName`."""
    if not isinstance(name, str) or not INSTANCE_NAME_RE.match(name):
        raise InvalidInstanceName(
            "instance name {!r} is invalid; use 1-32 characters from [a-z0-9._-] "
            "starting with a letter or digit".format(name)
        )
    return name


def create_instance(
    data_root: Path,
    name: str,
    *,
    host: str = "127.0.0.1",
    port: Optional[int] = None,
    provider: str = "mock",
    provider_options: Optional[Dict[str, Any]] = None,
    port_range: Tuple[int, int] = DEFAULT_PORT_RANGE,
    allow_remote: bool = False,
    token_label: str = "default",
    overwrite: bool = False,
) -> Tuple[Instance, str]:
    """Create a new instance and return ``(instance, initial_raw_token)``."""
    name = validate_instance_name(name)
    directory = instance_dir(Path(data_root), name)
    if directory.exists() and not overwrite:
        raise InstanceExists("instance {!r} already exists at {}".format(name, directory))

    ensure_private_dir(instances_root(Path(data_root)))
    temporary = directory.with_name("{}.creating".format(directory.name))
    if temporary.exists():
        shutil.rmtree(temporary, ignore_errors=True)

    try:
        ensure_private_dir(temporary, PRIVATE_DIR_MODE)
        chosen_port = _choose_port(Path(data_root), name, host, port, port_range)
        config = default_config(
            name,
            host=host,
            port=chosen_port,
            provider=provider,
            allow_remote=allow_remote,
            provider_options=provider_options,
        )
        parse_config(config.to_dict(), source="generated config")  # self-check

        save_config(temporary / "config.json", config)
        write_private_json(temporary / "session.json", {"version": 1, "data": {}})
        raw_token, record = new_token_record(token_label)
        save_token_store(temporary / "tokens.json", {"version": 1, "tokens": [record]})
        ensure_private_dir(temporary / "state", PRIVATE_DIR_MODE)
        (temporary / "state" / "gateway.log").touch()

        if directory.exists():
            shutil.rmtree(directory)
        temporary.rename(directory)
    except Exception:
        shutil.rmtree(temporary, ignore_errors=True)
        raise

    instance = Instance(name, Path(data_root), load_config(directory / "config.json"))
    return instance, raw_token


def resolve_instance(data_root: Path, name: str) -> Instance:
    """Load one instance by name, raising when it is missing or malformed."""
    name = validate_instance_name(name)
    directory = instance_dir(Path(data_root), name)
    if not directory.is_dir():
        raise InstanceNotFound("instance {!r} was not found under {}".format(name, directory.parent))
    config = load_config(directory / "config.json")
    if config.instance != name:
        raise ConfigError(
            "instance directory {!r} contains a config for {!r}".format(name, config.instance)
        )
    return Instance(name, Path(data_root), config)


def list_instances(data_root: Path) -> List[InstanceListing]:
    """Enumerate every instance directory, including the broken ones."""
    root = instances_root(Path(data_root))
    if not root.is_dir():
        return []
    listings: List[InstanceListing] = []
    for entry in sorted(root.iterdir(), key=lambda item: item.name):
        if not entry.is_dir() or entry.name.endswith(".creating"):
            continue
        listings.append(_listing_for(entry))
    return listings


def used_ports(data_root: Path, *, exclude: Optional[str] = None) -> List[int]:
    """Return every port already claimed by another instance of this root."""
    ports: List[int] = []
    for listing in list_instances(data_root):
        if listing.name == exclude or listing.port is None:
            continue
        ports.append(int(listing.port))
    return ports


def read_session(instance: Instance) -> Dict[str, Any]:
    """Load the instance's session file, returning an empty mapping when absent."""
    if not instance.session_file.exists():
        return {}
    payload = read_json_file(instance.session_file)
    if not isinstance(payload, dict):
        raise ConfigError("{} must contain a JSON object".format(instance.session_file.name))
    data = payload.get("data", {})
    if not isinstance(data, dict):
        raise ConfigError("{}: 'data' must be an object".format(instance.session_file.name))
    return dict(data)


def load_tokens(instance: Instance) -> Dict[str, Any]:
    """Load the instance's token store."""
    return load_token_store(instance.tokens_file)


def _listing_for(entry: Path) -> InstanceListing:
    try:
        config = load_config(entry / "config.json")
    except ConfigError as exc:
        return InstanceListing(
            name=entry.name,
            directory=entry,
            port=None,
            provider=None,
            host=None,
            auth_enabled=None,
            valid=False,
            error=str(exc),
        )
    return InstanceListing(
        name=entry.name,
        directory=entry,
        port=config.server.port,
        provider=config.provider.type,
        host=config.server.host,
        auth_enabled=config.auth.enabled,
        valid=True,
    )


def _choose_port(
    data_root: Path,
    name: str,
    host: str,
    port: Optional[int],
    port_range: Tuple[int, int],
) -> int:
    reserved = used_ports(data_root, exclude=name)
    if port is not None:
        if int(port) in reserved:
            raise PortUnavailable("port {} is already claimed by another instance".format(port))
        if not is_port_available(host, int(port)):
            raise PortUnavailable("port {} on {} is already in use".format(port, host))
        return int(port)
    return find_available_port(host, port_range, reserved)
