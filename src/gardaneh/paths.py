"""On-disk layout and permission helpers for the gateway data root.

Everything that belongs to one instance lives inside that instance's own
directory::

    <data_root>/
        instances/
            <name>/
                config.json    per-instance configuration (0644)
                session.json   per-instance session/credential data (0600)
                tokens.json    per-instance access tokens, stored hashed (0600)
                state/         runtime state, logs and pid files (0700)

The layout is deliberately explicit: no instance ever reads or writes another
instance's configuration, session file or token file.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, List

from .errors import ConfigError

APP_DIR_NAME = "gardaneh"
INSTANCES_DIRNAME = "instances"
CONFIG_FILENAME = "config.json"
SESSION_FILENAME = "session.json"
TOKENS_FILENAME = "tokens.json"
STATE_DIRNAME = "state"
LOG_FILENAME = "gateway.log"
PID_FILENAME = "gateway.pid"

PRIVATE_DIR_MODE = 0o700
PRIVATE_FILE_MODE = 0o600
PUBLIC_FILE_MODE = 0o644

MAX_JSON_BYTES = 4 * 1024 * 1024


def default_data_root() -> Path:
    """Return the data root, honouring ``GARDANEH_HOME`` if it is set."""
    override = os.environ.get("GARDANEH_HOME")
    if override:
        return Path(override).expanduser().resolve()
    xdg = os.environ.get("XDG_DATA_HOME")
    base = Path(xdg).expanduser() if xdg else Path.home() / ".local" / "share"
    return (base / APP_DIR_NAME).resolve()


def instances_root(data_root: Path) -> Path:
    return Path(data_root) / INSTANCES_DIRNAME


def instance_dir(data_root: Path, name: str) -> Path:
    return instances_root(data_root) / name


def config_path(data_root: Path, name: str) -> Path:
    return instance_dir(data_root, name) / CONFIG_FILENAME


def session_path(data_root: Path, name: str) -> Path:
    return instance_dir(data_root, name) / SESSION_FILENAME


def tokens_path(data_root: Path, name: str) -> Path:
    return instance_dir(data_root, name) / TOKENS_FILENAME


def state_dir(data_root: Path, name: str) -> Path:
    return instance_dir(data_root, name) / STATE_DIRNAME


def log_path(data_root: Path, name: str) -> Path:
    return state_dir(data_root, name) / LOG_FILENAME


def pid_path(data_root: Path, name: str) -> Path:
    return state_dir(data_root, name) / PID_FILENAME


def ensure_private_dir(path: Path, mode: int = PRIVATE_DIR_MODE) -> Path:
    """Create *path* if needed and force its permission bits."""
    path = Path(path)
    path.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path, mode)
    except OSError:  # pragma: no cover - platform dependent
        pass
    return path


def ensure_public_dir(path: Path) -> Path:
    path = Path(path)
    path.mkdir(parents=True, exist_ok=True)
    return path


def write_json_file(path: Path, payload: Any, *, mode: int = PUBLIC_FILE_MODE) -> None:
    """Write JSON atomically, so a crash never leaves a half-written file."""
    path = Path(path)
    ensure_private_dir(path.parent)
    text = json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    tmp = path.with_name(path.name + ".tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
        os.chmod(path, mode)
    except OSError as exc:
        _unlink_quietly(tmp)
        raise ConfigError("cannot write {}: {}".format(path.name, exc))


def write_private_json(path: Path, payload: Any) -> None:
    """Write JSON that must never be world-readable."""
    write_json_file(path, payload, mode=PRIVATE_FILE_MODE)


def read_json_file(path: Path) -> Any:
    """Read and parse a JSON file with a size ceiling."""
    path = Path(path)
    if not path.exists():
        raise ConfigError("missing file: {}".format(path.name))
    try:
        size = path.stat().st_size
    except OSError as exc:
        raise ConfigError("cannot stat {}: {}".format(path.name, exc))
    if size > MAX_JSON_BYTES:
        raise ConfigError("{} is too large ({} bytes)".format(path.name, size))
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigError("cannot read {}: {}".format(path.name, exc))
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise ConfigError("{} is not valid JSON: {}".format(path.name, exc))


def file_mode(path: Path) -> int:
    return path.stat().st_mode & 0o777


def permission_problems(path: Path, expected_mode: int) -> List[str]:
    """Return human-readable problems for one file's permission bits."""
    problems: List[str] = []
    path = Path(path)
    if not path.exists():
        problems.append("{} is missing".format(path.name))
        return problems
    actual = file_mode(path)
    if actual != expected_mode:
        problems.append(
            "{} has mode {:03o}, expected {:03o}".format(path.name, actual, expected_mode)
        )
    return problems


def _unlink_quietly(path: Path) -> None:
    try:
        path.unlink()
    except OSError:
        pass
