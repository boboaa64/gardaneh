"""Ordered multi-service provider with automatic failover.

A *chain* fronts several upstream services instead of one. Requests go to the
first healthy member in the configured order; if that member fails, times
out or gets rate-limited, the attempt moves to the next member, and the failed
member is parked for a cooldown window so later requests skip it.

Design notes:

* members are declarative — ``{"name", "type", "options"}`` entries inside the
  instance's own ``config.json``,
* chains cannot be nested, so the reading order stays obvious,
* a member may name ``session_key`` to pull its own credential block out of
  the instance's own ``session.json``, keeping sessions separated,
* a background health loop re-probes parked members every
  ``health_interval_seconds`` and clears the cooldown as soon as one recovers,
* the health snapshot is written to this instance's own state directory, so a
  restart keeps the knowledge and the CLI can report which member is active,
* a failed attempt only ever reports ``{"service", "type", "message"}``; an
  upstream body or credential is never copied into the error.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from ..errors import ConfigError, ProviderError
from ..paths import read_json_file, write_private_json
from .base import ChatMessage, ChatResult, Provider, ProviderInfo

HEALTH_FILENAME = "chain-health.json"
DEFAULT_COOLDOWN_SECONDS = 60.0
MIN_COOLDOWN_SECONDS = 0.0
MAX_COOLDOWN_SECONDS = 3600.0
DEFAULT_HEALTH_INTERVAL_SECONDS = 15.0
MIN_HEALTH_INTERVAL_SECONDS = 1.0
MAX_HEALTH_INTERVAL_SECONDS = 600.0
DEFAULT_MAX_ATTEMPTS = 4
MAX_SERVICES = 32
STRATEGIES = ("failover", "round_robin")
NESTED_TYPE = "chain"
MAX_DETAIL_CHARS = 200


@dataclass
class ServiceState:
    """Health bookkeeping for one member of the chain."""

    name: str
    provider_type: str
    failures: int = 0
    successes: int = 0
    cooldown_until: float = 0.0
    last_error: str = ""
    last_probe_at: float = 0.0
    last_probe_ok: Optional[bool] = None

    def is_healthy(self, now: Optional[float] = None) -> bool:
        return self.cooldown_until <= (time.time() if now is None else now)

    def as_dict(self, now: Optional[float] = None) -> Dict[str, Any]:
        moment = time.time() if now is None else now
        return {
            "name": self.name,
            "type": self.provider_type,
            "healthy": self.is_healthy(moment),
            "cooldown_remaining_seconds": round(max(0.0, self.cooldown_until - moment), 1),
            "failures": self.failures,
            "successes": self.successes,
            "last_error": self.last_error,
            "last_probe_ok": self.last_probe_ok,
            "last_probe_age_seconds": (
                round(moment - self.last_probe_at, 1) if self.last_probe_at else None
            ),
        }


class ChainProvider(Provider):
    """Failover across an ordered list of upstream services."""

    provider_type = "chain"

    def __init__(
        self,
        options: Mapping[str, Any],
        session: Mapping[str, Any],
        context: Optional[Mapping[str, Any]] = None,
    ) -> None:
        super().__init__(options, session, context)
        self.cooldown_seconds = self._number_option(
            "cooldown_seconds", DEFAULT_COOLDOWN_SECONDS, MIN_COOLDOWN_SECONDS, MAX_COOLDOWN_SECONDS
        )
        self.health_interval_seconds = self._number_option(
            "health_interval_seconds",
            DEFAULT_HEALTH_INTERVAL_SECONDS,
            MIN_HEALTH_INTERVAL_SECONDS,
            MAX_HEALTH_INTERVAL_SECONDS,
        )
        self.max_attempts = self._int_option("max_attempts", DEFAULT_MAX_ATTEMPTS, 1, MAX_SERVICES)
        self.strategy = str(self.options.get("strategy", STRATEGIES[0])).strip().lower()
        if self.strategy not in STRATEGIES:
            raise ConfigError(
                "provider.options.strategy must be one of {}".format(", ".join(STRATEGIES))
            )
        self._states: List[ServiceState] = []
        self._members: List[Provider] = []
        self._lock = threading.Lock()
        self._round_robin_index = 0
        self._health_thread: Optional[threading.Thread] = None
        self._health_stop = threading.Event()
        self._probe_enabled = bool(self.options.get("health_probe_enabled", True))
        self._build_members()
        self._health_file = self._resolve_health_file()
        self._load_health()

    # -- construction --------------------------------------------------
    def _build_members(self) -> None:
        services = self.options.get("services")
        if not isinstance(services, list) or not services:
            raise ConfigError(
                "provider.options.services must be a non-empty array for provider type 'chain'"
            )
        if len(services) > MAX_SERVICES:
            raise ConfigError(
                "provider.options.services accepts at most {} entries".format(MAX_SERVICES)
            )
        from .registry import create_provider  # late import: the registry imports this module

        seen: List[str] = []
        for index, entry in enumerate(services):
            if not isinstance(entry, dict):
                raise ConfigError("services[{}] must be an object".format(index))
            member_type = str(entry.get("type", "")).strip().lower()
            if not member_type:
                raise ConfigError("services[{}] needs a 'type'".format(index))
            if member_type == NESTED_TYPE:
                raise ConfigError(
                    "services[{}]: chains cannot be nested; list the services directly".format(index)
                )
            name = str(entry.get("name") or "service-{}".format(index + 1)).strip()
            if not name:
                raise ConfigError("services[{}] has an empty name".format(index))
            if name in seen:
                raise ConfigError("service name {!r} is used more than once".format(name))
            seen.append(name)
            member_options = entry.get("options", {})
            if not isinstance(member_options, dict):
                raise ConfigError("services[{}].options must be an object".format(index))
            provider = create_provider(
                member_type, member_options, self._member_session(member_options, index)
            )
            self._states.append(ServiceState(name=name, provider_type=member_type))
            self._members.append(provider)

    def _member_session(self, member_options: Mapping[str, Any], index: int) -> Dict[str, Any]:
        shared = dict(self.session)
        key = member_options.get("session_key")
        if key is None:
            return shared
        if not isinstance(key, str) or not key.strip():
            raise ConfigError(
                "services[{}].options.session_key must be a non-empty string".format(index)
            )
        block = self.session.get(key.strip())
        if block is None:
            return shared
        if not isinstance(block, dict):
            raise ConfigError(
                "services[{}]: session block {!r} must be an object".format(index, key)
            )
        shared.update(block)
        return shared

    def _number_option(self, key: str, default: float, minimum: float, maximum: float) -> float:
        value = self.options.get(key, default)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ConfigError("provider.options.{} must be a number".format(key))
        if not minimum <= float(value) <= maximum:
            raise ConfigError(
                "provider.options.{} must be between {} and {}".format(key, minimum, maximum)
            )
        return float(value)

    def _int_option(self, key: str, default: int, minimum: int, maximum: int) -> int:
        value = self.options.get(key, default)
        if isinstance(value, bool) or not isinstance(value, int):
            raise ConfigError("provider.options.{} must be an integer".format(key))
        if not minimum <= value <= maximum:
            raise ConfigError(
                "provider.options.{} must be between {} and {}".format(key, minimum, maximum)
            )
        return int(value)

    # -- health --------------------------------------------------------
    def _resolve_health_file(self):
        if not self.options.get("persist_health", True):
            return None
        state_dir = self.state_dir
        if state_dir is None:
            return None
        return state_dir / HEALTH_FILENAME

    def _load_health(self) -> None:
        if self._health_file is None or not self._health_file.exists():
            return
        try:
            payload = read_json_file(self._health_file)
        except (ConfigError, OSError):
            return
        if not isinstance(payload, dict):
            return
        saved = payload.get("services")
        if not isinstance(saved, dict):
            return
        for state in self._states:
            entry = saved.get(state.name)
            if not isinstance(entry, dict):
                continue
            state.failures = int(entry.get("failures", 0) or 0)
            state.successes = int(entry.get("successes", 0) or 0)
            try:
                state.cooldown_until = float(entry.get("cooldown_until", 0.0) or 0.0)
            except (TypeError, ValueError):
                state.cooldown_until = 0.0
            state.last_error = str(entry.get("last_error", "") or "")

    def _save_health(self) -> None:
        if self._health_file is None:
            return
        payload = {
            "version": 1,
            "updated_at": time.time(),
            "strategy": self.strategy,
            "active_service": self.active_service(),
            "services": {
                state.name: {
                    "type": state.provider_type,
                    "failures": state.failures,
                    "successes": state.successes,
                    "cooldown_until": state.cooldown_until,
                    "last_error": state.last_error,
                }
                for state in self._states
            },
        }
        try:
            write_private_json(self._health_file, payload)
        except (ConfigError, OSError):
            return

    def start_health_loop(self) -> bool:
        """Start the periodic probe loop once; returns whether it is running."""
        if not self._probe_enabled or self.health_interval_seconds <= 0:
            return False
        with self._lock:
            if self._health_thread is not None and self._health_thread.is_alive():
                return True
            self._health_stop.clear()
            self._health_thread = threading.Thread(
                target=self._health_loop, name="gardaneh-chain-health", daemon=True
            )
            self._health_thread.start()
            return True

    def stop_health_loop(self) -> None:
        self._health_stop.set()
        thread = self._health_thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=self.health_interval_seconds + 1.0)
        self._health_thread = None

    def _health_loop(self) -> None:
        while not self._health_stop.wait(self.health_interval_seconds):
            self.probe_all()
            self._save_health()

    def probe_all(self) -> List[Dict[str, Any]]:
        """Probe every parked member and clear the ones that recovered."""
        now = time.time()
        results: List[Dict[str, Any]] = []
        for state, member in zip(self._states, self._members):
            if state.is_healthy(now):
                continue
            ok = self._probe_member(member)
            state.last_probe_at = time.time()
            state.last_probe_ok = ok
            if ok:
                state.cooldown_until = 0.0
                state.last_error = ""
            else:
                state.cooldown_until = time.time() + self.cooldown_seconds
            results.append(state.as_dict())
        return results

    @staticmethod
    def _probe_member(member: Provider) -> bool:
        try:
            return bool(member.probe())
        except Exception:
            return False

    # -- capability ----------------------------------------------------
    def services(self) -> Sequence[ServiceState]:
        return tuple(self._states)

    def active_service(self) -> Optional[str]:
        """Return the member that would serve the next request."""
        now = time.time()
        for state in self._states:
            if state.is_healthy(now):
                return state.name
        return self._states[0].name if self._states else None

    def status(self) -> Dict[str, Any]:
        now = time.time()
        return {
            "provider": self.provider_type,
            "strategy": self.strategy,
            "cooldown_seconds": self.cooldown_seconds,
            "health_interval_seconds": self.health_interval_seconds,
            "max_attempts": self.max_attempts,
            "active_service": self.active_service(),
            "services": [state.as_dict(now) for state in self._states],
            "updated_at": _iso(now),
        }

    def list_models(self) -> List[str]:
        models: List[str] = []
        for member in self._members:
            try:
                found = member.list_models()
            except (ProviderError, ValueError, OSError):
                continue
            for model in found:
                if model not in models:
                    models.append(model)
        return models

    def describe(self) -> ProviderInfo:
        return ProviderInfo(
            type=self.provider_type,
            models=self.list_models(),
            detail=self.status(),
        )

    def ready(self) -> bool:
        now = time.time()
        return any(
            state.is_healthy(now) and member.ready()
            for state, member in zip(self._states, self._members)
        )

    # -- work ----------------------------------------------------------
    def chat(
        self,
        model: str,
        messages: Sequence[ChatMessage],
        *,
        temperature: float = 0.2,
        max_tokens: Optional[int] = None,
    ) -> ChatResult:
        self.start_health_loop()
        candidates = self._candidates()
        attempts: List[Dict[str, Any]] = []
        for position, (state, member) in enumerate(candidates):
            try:
                result = member.chat(model, messages, temperature=temperature, max_tokens=max_tokens)
            except (ProviderError, ValueError, OSError) as exc:
                self._mark_failure(state, exc)
                attempts.append(_attempt(state, exc, position))
                continue
            self._mark_success(state)
            self._save_health()
            return ChatResult(
                model=result.model,
                text=result.text,
                usage=result.usage,
                raw=result.raw,
                tool_calls=result.tool_calls,
                via=state.name,
            )
        self._save_health()
        raise ProviderError(
            "every service in the chain failed ({} attempt(s))".format(len(attempts)),
            detail={"attempts": attempts, "services": len(self._states)},
        )

    def close(self) -> None:
        self.stop_health_loop()
        self._save_health()
        for member in self._members:
            try:
                member.close()
            except Exception:  # pragma: no cover - shutdown is best effort
                continue

    # -- internals -----------------------------------------------------
    def _ordered(self) -> List[Tuple[ServiceState, Provider]]:
        pairs: List[Tuple[ServiceState, Provider]] = list(zip(self._states, self._members))
        if self.strategy == "round_robin" and pairs:
            offset = self._round_robin_index % len(pairs)
            pairs = pairs[offset:] + pairs[:offset]
            self._round_robin_index += 1
        return pairs

    def _candidates(self) -> List[Tuple[ServiceState, Provider]]:
        ordered = self._ordered()
        now = time.time()
        healthy = [pair for pair in ordered if pair[0].is_healthy(now)]
        pool = healthy or ordered
        return pool[: self.max_attempts]

    def _mark_success(self, state: ServiceState) -> None:
        state.successes += 1
        state.failures = 0
        state.cooldown_until = 0.0
        state.last_error = ""

    def _mark_failure(self, state: ServiceState, error: BaseException) -> None:
        state.failures += 1
        state.last_error = _short(str(getattr(error, "message", error)))
        state.cooldown_until = time.time() + self.cooldown_seconds


def _attempt(state: ServiceState, error: BaseException, position: int) -> Dict[str, Any]:
    return {
        "service": state.name,
        "type": state.provider_type,
        "position": position,
        "error": str(getattr(error, "code", "provider_error")),
        "message": _short(str(getattr(error, "message", error))),
    }


def _short(text: str) -> str:
    text = " ".join(text.split())
    if len(text) > MAX_DETAIL_CHARS:
        return text[:MAX_DETAIL_CHARS] + "..."
    return text


def _iso(moment: float) -> str:
    from datetime import datetime, timezone

    return datetime.fromtimestamp(moment, timezone.utc).replace(microsecond=0).isoformat()
