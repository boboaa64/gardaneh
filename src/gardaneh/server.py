"""HTTP surface: routing, authentication and request limits.

The server is deliberately conservative:

* it binds to loopback unless the config explicitly acknowledges exposure,
* it refuses chunked bodies rather than guessing at their length,
* it caps the request body before allocating anything for it,
* it emits a single JSON envelope for every outcome, including failures.
"""

from __future__ import annotations

import json
import logging
import os
import signal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, Optional, Tuple
from urllib.parse import urlsplit

from . import __version__
from .errors import (
    AuthError,
    GatewayError,
    InvalidRequest,
    MethodNotAllowed,
    NotFoundError,
    RequestTooLarge,
)
from .instances import Instance
from .logging_setup import configure_logging
from .mcp import McpServer
from .service import GatewayService

SERVER_VERSION = "gardaneh/{}".format(__version__)
JSON_CONTENT_TYPE = "application/json; charset=utf-8"
DEFAULT_HTTP_STATUS = 500

RouteResult = Tuple[int, Any, Dict[str, str]]


class GatewayRequestHandler(BaseHTTPRequestHandler):
    """One HTTP request handler per connection."""

    protocol_version = "HTTP/1.0"
    server_version = SERVER_VERSION
    sys_version = ""

    # -- HTTP verbs ----------------------------------------------------
    def do_GET(self) -> None:  # noqa: N802 - name mandated by BaseHTTPRequestHandler
        self._handle("GET")

    def do_POST(self) -> None:  # noqa: N802
        self._handle("POST")

    def do_HEAD(self) -> None:  # noqa: N802
        self._handle("HEAD")

    def do_PUT(self) -> None:  # noqa: N802
        self._handle("PUT")

    def do_DELETE(self) -> None:  # noqa: N802
        self._handle("DELETE")

    def do_PATCH(self) -> None:  # noqa: N802
        self._handle("PATCH")

    # -- routing -------------------------------------------------------
    @property
    def service(self) -> GatewayService:
        return self.server.service  # type: ignore[attr-defined]

    @property
    def logger(self) -> logging.Logger:
        return self.server.logger  # type: ignore[attr-defined]

    def _handle(self, method: str) -> None:
        status = DEFAULT_HTTP_STATUS
        payload: Any = None
        headers: Dict[str, str] = {}
        try:
            path = urlsplit(self.path).path
            route = path.rstrip("/") or "/"
            if method in ("GET", "HEAD"):
                status, payload, headers = self._route_read(route)
            elif method == "POST":
                status, payload, headers = self._route_post(route)
            else:
                raise MethodNotAllowed("{} is not supported".format(method))
        except GatewayError as exc:
            status, payload, headers = exc.http_status, exc.to_payload(), self._headers_for(exc)
        except Exception:  # pragma: no cover - last-resort guard
            self.logger.exception("unhandled error while serving %s", self.path)
            status = DEFAULT_HTTP_STATUS
            payload = {"error": {"type": "internal_error", "message": "internal error"}}
            headers = {}
        self._respond(method, status, payload, headers)

    def _route_read(self, route: str) -> RouteResult:
        if route == "/healthz":
            snapshot = self.service.status()
            return 200, {
                "status": "ok",
                "instance": self.service.name,
                "active_service": snapshot.get("active_service"),
            }, {}
        if route == "/readyz":
            ready = self.service.ready()
            return (200 if ready else 503), {"status": "ready" if ready else "not_ready",
                                             "instance": self.service.name}, {}
        if route == "/":
            return 200, {"name": "gardaneh", "version": __version__, "instance": self.service.name}, {}
        self._authorize()
        if route == "/v1/models":
            return 200, {"object": "list",
                         "data": [{"id": model, "object": "model",
                                   "owned_by": self.service.config.provider.type}
                                  for model in self.service.models()]}, {}
        if route == "/v1/info":
            return 200, self.service.info(), {}
        if route == "/status":
            return 200, self.service.status(), {}
        if route == "/mcp":
            raise MethodNotAllowed("MCP requires POST on this endpoint")
        raise NotFoundError("no route for {}".format(route))

    def _route_post(self, route: str) -> RouteResult:
        self._authorize()
        body = self._read_json_body()
        if route == "/v1/chat/completions":
            return 200, self.service.chat(body), {}
        if route == "/mcp":
            response = McpServer(self.service).handle_raw(self._raw_body or "")
            if response is None:
                return 202, None, {}
            return 200, _json_or_text(response), {}
        raise NotFoundError("no route for {}".format(route))

    # -- helpers -------------------------------------------------------
    def _authorize(self) -> None:
        if not self.service.auth_enabled:
            return
        if not self.service.authenticate(self.headers.get("Authorization")):
            raise AuthError("a valid bearer token is required for this instance")

    def _read_json_body(self) -> Any:
        raw = self._read_body()
        self._raw_body = raw
        if not raw:
            raise InvalidRequest("a JSON request body is required")
        try:
            return json.loads(raw)
        except json.JSONDecodeError as exc:
            raise InvalidRequest("request body is not valid JSON: {}".format(exc.msg))

    def _read_body(self) -> str:
        self._raw_body = ""
        if self.headers.get("Transfer-Encoding"):
            raise InvalidRequest("chunked request bodies are not supported")
        declared = self.headers.get("Content-Length")
        if declared is None:
            return ""
        try:
            length = int(declared)
        except (TypeError, ValueError):
            raise InvalidRequest("Content-Length must be an integer")
        if length < 0:
            raise InvalidRequest("Content-Length must not be negative")
        if length == 0:
            return ""
        limit = self.service.config.server.max_body_bytes
        if length > limit:
            raise RequestTooLarge(
                "request body of {} bytes exceeds the {}-byte limit".format(length, limit),
                detail={"max_body_bytes": limit},
            )
        return self.rfile.read(length).decode("utf-8", errors="replace")

    @staticmethod
    def _headers_for(error: GatewayError) -> Dict[str, str]:
        if isinstance(error, AuthError):
            return {"WWW-Authenticate": 'Bearer realm="gardaneh"'}
        return {}

    def _respond(self, method: str, status: int, payload: Any, headers: Dict[str, str]) -> None:
        body = b""
        if payload is not None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        if body:
            self.send_header("Content-Type", JSON_CONTENT_TYPE)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for key, value in headers.items():
            self.send_header(key, value)
        self.end_headers()
        if body and method != "HEAD":
            self.wfile.write(body)
        self.logger.info(
            "%s %s -> %d (%d bytes)", method, self.path, status, len(body)
        )

    # Silence the default stderr logger; everything goes through logging.
    def log_message(self, fmt: str, *args: Any) -> None:  # noqa: A003
        self.logger.debug("%s - %s", self.address_string(), fmt % args)

    def log_error(self, fmt: str, *args: Any) -> None:  # noqa: A003
        self.logger.warning("%s - %s", self.address_string(), fmt % args)


class GatewayHTTPServer(ThreadingHTTPServer):
    """Threaded HTTP server bound to one :class:`GatewayService`."""

    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address: Tuple[str, int], service: GatewayService,
                 logger: logging.Logger) -> None:
        self.service = service
        self.logger = logger
        super().__init__(address, GatewayRequestHandler)


def build_server(service: GatewayService, *, host: Optional[str] = None,
                 port: Optional[int] = None, logger: Optional[logging.Logger] = None
                 ) -> GatewayHTTPServer:
    """Create (but do not start) the HTTP server for one instance."""
    config = service.config
    bind_host = host if host is not None else config.server.host
    bind_port = int(port if port is not None else config.server.port)
    resolved_logger = logger or service.logger
    return GatewayHTTPServer((bind_host, bind_port), service, resolved_logger)


def run_instance(instance: Instance, *, logger: Optional[logging.Logger] = None) -> int:
    """Serve one instance in the foreground until interrupted."""
    config = instance.config
    log = logger or configure_logging(config.logging.level, instance.log_file)
    service = GatewayService(instance, log)
    service.start_background()
    server = build_server(service, logger=log)
    _install_signal_handlers()
    _write_pid_file(instance)
    log.info(
        "serving instance=%s address=%s provider=%s",
        instance.name,
        "{}:{}".format(*server.server_address[:2]),
        config.provider.type,
    )
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        log.info("shutdown requested")
    finally:
        server.server_close()
        service.close()
        _remove_pid_file(instance)
    return 0


def _install_signal_handlers() -> None:
    def _stop(_signum: int, _frame: Any) -> None:
        raise KeyboardInterrupt

    for name in ("SIGINT", "SIGTERM"):
        number = getattr(signal, name, None)
        if number is None:
            continue
        try:
            signal.signal(number, _stop)
        except (ValueError, OSError, RuntimeError):
            # Not the main thread (embedded use) - fine, skip.
            continue


def _write_pid_file(instance: Instance) -> None:
    try:
        instance.pid_file.parent.mkdir(parents=True, exist_ok=True)
        instance.pid_file.write_text(str(os.getpid()) + "\n", encoding="utf-8")
        instance.pid_file.chmod(0o600)
    except OSError:
        pass


def _remove_pid_file(instance: Instance) -> None:
    try:
        instance.pid_file.unlink()
    except OSError:
        pass


def _json_or_text(raw: str) -> Any:
    """Return already-serialised JSON when possible, else a wrapper."""
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return {"content": [{"type": "text", "text": raw}]}
