"""Shared test helpers. Importing this module also prepares ``sys.path``."""

from __future__ import annotations

import json
import logging
import pathlib
import shutil
import socket
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from typing import Any, Dict, Optional, Tuple

PROJECT_ROOT = pathlib.Path(__file__).resolve().parents[1]
SRC = PROJECT_ROOT / "src"
if str(SRC) not in sys.path:  # pragma: no cover - import side effect
    sys.path.insert(0, str(SRC))

from gardaneh.instances import create_instance  # noqa: E402
from gardaneh.service import GatewayService  # noqa: E402
from gardaneh.server import build_server  # noqa: E402


def temp_root(prefix: str = "gardaneh-test-") -> pathlib.Path:
    return pathlib.Path(tempfile.mkdtemp(prefix=prefix))


def cleanup(path: pathlib.Path) -> None:
    shutil.rmtree(path, ignore_errors=True)


def quiet_logger(name: str = "gardaneh.test") -> logging.Logger:
    logger = logging.getLogger(name)
    logger.addHandler(logging.NullHandler())
    logger.propagate = False
    return logger


def make_instance(root: pathlib.Path, name: str = "alpha", **kwargs: Any):
    """Create an instance and return ``(instance, raw_token)``."""
    return create_instance(root, name, **kwargs)


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class RunningServer:
    """A gateway server bound to an ephemeral port, for end-to-end tests."""

    def __init__(self, instance) -> None:
        self.instance = instance
        self.service = GatewayService(instance, quiet_logger())
        self.service.start_background()
        self.server = build_server(self.service, host="127.0.0.1", port=0,
                                   logger=quiet_logger())
        self.port = int(self.server.server_address[1])
        self._thread = threading.Thread(target=self.server.serve_forever,
                                        kwargs={"poll_interval": 0.1}, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.service.close()
        self._thread.join(timeout=5)

    def __enter__(self) -> "RunningServer":
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.stop()


def http(
    port: int,
    method: str,
    path: str,
    *,
    body: Optional[Dict[str, Any]] = None,
    token: Optional[str] = None,
    headers: Optional[Dict[str, str]] = None,
) -> Tuple[int, Any]:
    """Perform one HTTP request and return ``(status, decoded_body)``."""
    url = "http://127.0.0.1:{}{}".format(port, path)
    payload = json.dumps(body).encode("utf-8") if body is not None else None
    request = urllib.request.Request(url, data=payload, method=method)
    if payload is not None:
        request.add_header("Content-Type", "application/json")
    if token:
        request.add_header("Authorization", "Bearer {}".format(token))
    for key, value in (headers or {}).items():
        request.add_header(key, value)
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            raw = response.read().decode("utf-8")
            return response.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8")
        try:
            return exc.code, json.loads(raw)
        except json.JSONDecodeError:
            return exc.code, raw


def raw_http(port: int, request_bytes: bytes, read_bytes: int = 400) -> bytes:
    """Send raw bytes so protocol-level limits can be exercised."""
    with socket.create_connection(("127.0.0.1", port), timeout=5) as sock:
        sock.sendall(request_bytes)
        return sock.recv(read_bytes)
