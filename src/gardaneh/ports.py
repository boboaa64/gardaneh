"""Port discovery and per-instance port allocation.

An instance stores its chosen port inside its own ``config.json``. The
allocator never hands the same port to two instances of the same data root,
and it re-checks availability at allocation time so a port that a foreign
process grabbed in the meantime is skipped.
"""

from __future__ import annotations

import socket
from typing import Iterable, Optional, Sequence

from .errors import PortUnavailable

DEFAULT_PORT_RANGE = (8800, 8900)
PROBE_TIMEOUT_SECONDS = 0.2


def is_port_available(host: str, port: int) -> bool:
    """Return ``True`` when ``host:port`` can be bound right now."""
    if not 0 < int(port) < 65536:
        return False
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((host, int(port)))
        except OSError:
            return False
    return True


def find_available_port(
    host: str,
    port_range: Sequence[int] = DEFAULT_PORT_RANGE,
    taken: Iterable[int] = (),
) -> int:
    """Return the first free port in *port_range* that is not already *taken*."""
    start, end = int(port_range[0]), int(port_range[1])
    if start >= end:
        raise PortUnavailable("port range {}-{} is empty".format(start, end))
    reserved = {int(port) for port in taken}
    for port in range(start, end):
        if port in reserved:
            continue
        if is_port_available(host, port):
            return port
    raise PortUnavailable(
        "no free port in range {}-{} on {}".format(start, end, host)
    )


def reservation_holder_hosts(host: str) -> Sequence[str]:
    """Return the host spellings treated as the same bind target."""
    if host in ("localhost", "::1"):
        return ("127.0.0.1", host)
    return (host,)


def force_available_probe(host: str, port: int) -> Optional[str]:
    """Return an error string when the port is busy, otherwise ``None``."""
    if is_port_available(host, port):
        return None
    return "port {} on {} is already in use".format(port, host)
