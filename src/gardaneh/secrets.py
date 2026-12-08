"""Access-token creation, hashing and constant-time verification.

Raw tokens are shown exactly once, at creation time. Only a salted-free
SHA-256 digest is persisted, inside the instance's own ``tokens.json``, which
is written with mode ``0600``. Token values are never written to logs.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from pathlib import Path
from typing import Any, Dict, Iterable, List, Tuple

from .errors import ConfigError
from .paths import read_json_file, write_private_json

TOKEN_PREFIX = "gardaneh_"
TOKEN_ENTROPY_BYTES = 32
TOKENS_SCHEMA_VERSION = 1


def generate_token() -> str:
    """Return a fresh, high-entropy bearer token."""
    return TOKEN_PREFIX + secrets.token_urlsafe(TOKEN_ENTROPY_BYTES)


def hash_token(token: str) -> str:
    """Return the hex SHA-256 digest stored on disk for *token*."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def fingerprint(token: str) -> str:
    """Return a short, non-reversible identifier safe to print."""
    return hash_token(token)[:12]


def verify_token(presented: str, stored_records: Iterable[Dict[str, Any]]) -> bool:
    """Compare *presented* against every stored digest in constant time."""
    if not presented:
        return False
    digest = hash_token(presented)
    matched = False
    for record in stored_records:
        stored = str(record.get("hash", ""))
        # compare_digest is called for every record so the loop never exits
        # early on a length or prefix mismatch.
        if hmac.compare_digest(stored, digest):
            matched = True
    return matched


def new_token_record(label: str) -> Tuple[str, Dict[str, Any]]:
    """Return ``(raw_token, record)`` for a freshly minted token."""
    raw = generate_token()
    record: Dict[str, Any] = {
        "id": secrets.token_hex(8),
        "label": label or "default",
        "hash": hash_token(raw),
        "fingerprint": fingerprint(raw),
        "created_at": _utc_now(),
        "revoked": False,
    }
    return raw, record


def load_token_store(path: Path) -> Dict[str, Any]:
    """Load a token store, rejecting anything that is not a mapping."""
    if not Path(path).exists():
        return {"version": TOKENS_SCHEMA_VERSION, "tokens": []}
    payload = read_json_file(Path(path))
    if not isinstance(payload, dict):
        raise ConfigError("{} must contain a JSON object".format(Path(path).name))
    tokens = payload.get("tokens", [])
    if not isinstance(tokens, list):
        raise ConfigError("{}: 'tokens' must be a list".format(Path(path).name))
    normalised: List[Dict[str, Any]] = []
    for item in tokens:
        if not isinstance(item, dict) or "hash" not in item:
            raise ConfigError("{}: every token record needs a 'hash'".format(Path(path).name))
        record = dict(item)
        record.setdefault("revoked", False)
        normalised.append(record)
    return {
        "version": int(payload.get("version", TOKENS_SCHEMA_VERSION)),
        "tokens": normalised,
    }


def save_token_store(path: Path, store: Dict[str, Any]) -> None:
    write_private_json(Path(path), store)


def active_records(store: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Return the records that are not revoked."""
    return [record for record in store.get("tokens", []) if not record.get("revoked")]


def _utc_now() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
