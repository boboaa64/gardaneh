"""Model Context Protocol server, usable over stdio or streamable HTTP.

The surface is deliberately small: three read-mostly tools and no filesystem
or shell access, so a client can never use this gateway to run commands on
the host.
"""

from __future__ import annotations

import json
import sys
from typing import IO, Any, Dict, List, Optional, Sequence

from . import __version__
from .api import parse_chat_request
from .errors import GatewayError, InvalidRequest
from .service import GatewayService

PROTOCOL_VERSION = "2024-11-05"
SERVER_NAME = "gardaneh"

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603

NOTIFICATION_METHODS = ("notifications/initialized", "notifications/cancelled")


def tool_definitions() -> List[Dict[str, Any]]:
    """Return the MCP tool catalogue exposed by every instance."""
    return [
        {
            "name": "gardaneh_info",
            "description": "Report the identity, address, provider and token count of this instance.",
            "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        },
        {
            "name": "list_models",
            "description": "List the model identifiers the configured provider can serve.",
            "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        },
        {
            "name": "chat_completion",
            "description": "Run one chat completion through this instance's provider.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "model": {"type": "string", "description": "Model identifier; defaults to the first available model."},
                    "messages": {
                        "type": "array",
                        "minItems": 1,
                        "items": {
                            "type": "object",
                            "properties": {
                                "role": {"type": "string", "enum": ["system", "user", "assistant", "tool"]},
                                "content": {"type": "string"},
                            },
                            "required": ["role", "content"],
                            "additionalProperties": False,
                        },
                    },
                    "temperature": {"type": "number", "minimum": 0, "maximum": 2},
                    "max_tokens": {"type": "integer", "minimum": 1},
                },
                "required": ["messages"],
                "additionalProperties": False,
            },
        },
    ]


class McpServer:
    """Translates MCP JSON-RPC traffic into :class:`GatewayService` calls."""

    def __init__(self, service: GatewayService) -> None:
        self.service = service

    # -- transport-agnostic entry points -------------------------------
    def handle_raw(self, raw: str) -> Optional[str]:
        """Handle one raw JSON document; returns the response text, if any."""
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            return json.dumps(self._error_response(None, PARSE_ERROR, "invalid JSON payload"))
        if isinstance(payload, list):
            return self.handle_batch(payload)
        response = self.handle_message(payload)
        return json.dumps(response) if response is not None else None

    def handle_batch(self, batch: Sequence[Any]) -> Optional[str]:
        if not batch:
            return json.dumps(self._error_response(None, INVALID_REQUEST, "empty batch"))
        responses = []
        for item in batch:
            response = self.handle_message(item)
            if response is not None:
                responses.append(response)
        if not responses:
            return None
        return json.dumps(responses)

    def handle_message(self, message: Any) -> Optional[Dict[str, Any]]:
        """Handle one decoded JSON-RPC message."""
        if not isinstance(message, dict):
            return self._error_response(None, INVALID_REQUEST, "message must be a JSON object")
        if message.get("jsonrpc") not in (None, "2.0"):
            return self._error_response(message.get("id"), INVALID_REQUEST, "jsonrpc must be '2.0'")

        request_id = message.get("id")
        method = message.get("method")
        if not isinstance(method, str) or not method:
            return self._error_response(request_id, INVALID_REQUEST, "missing method")
        params = message.get("params") or {}
        if not isinstance(params, dict):
            return self._error_response(request_id, INVALID_PARAMS, "params must be an object")

        if request_id is None and method in NOTIFICATION_METHODS:
            return None

        if method == "initialize":
            return self._result_response(
                request_id,
                {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": SERVER_NAME, "version": __version__},
                },
            )
        if method == "ping":
            return self._result_response(request_id, {})
        if method == "tools/list":
            return self._result_response(request_id, {"tools": tool_definitions()})
        if method == "tools/call":
            return self._call_tool(request_id, params)
        if method in NOTIFICATION_METHODS:
            return None
        return self._error_response(request_id, METHOD_NOT_FOUND, "unknown method {!r}".format(method))

    # -- tools ---------------------------------------------------------
    def _call_tool(self, request_id: Any, params: Dict[str, Any]) -> Dict[str, Any]:
        name = params.get("name")
        arguments = params.get("arguments", {})
        if not isinstance(name, str) or not name:
            return self._error_response(request_id, INVALID_PARAMS, "tool name is required")
        if not isinstance(arguments, dict):
            return self._error_response(request_id, INVALID_PARAMS, "arguments must be an object")
        try:
            if name == "gardaneh_info":
                return self._result_response(request_id, _text_result(self.service.info()))
            if name == "list_models":
                return self._result_response(
                    request_id, _text_result({"models": self.service.models()})
                )
            if name == "chat_completion":
                return self._result_response(
                    request_id, _text_result(self.service.chat(dict(arguments)))
                )
        except GatewayError as exc:
            return self._result_response(
                request_id, _text_result({"error": exc.code, "message": exc.message}, is_error=True)
            )
        return self._error_response(
            request_id, METHOD_NOT_FOUND, "unknown tool {!r}".format(name)
        )

    # -- response shapes -----------------------------------------------
    def _result_response(self, request_id: Any, result: Any) -> Dict[str, Any]:
        return {"jsonrpc": "2.0", "id": request_id, "result": result}

    def _error_response(self, request_id: Any, code: int, message: str) -> Dict[str, Any]:
        return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def serve_stdio(
    service: GatewayService,
    stdin: Optional[IO[str]] = None,
    stdout: Optional[IO[str]] = None,
) -> int:
    """Run the MCP loop over stdio until EOF.

    Diagnostics go to stderr; stdout carries nothing but JSON-RPC, as the
    stdio transport requires.
    """
    input_stream = stdin or sys.stdin
    output_stream = stdout or sys.stdout
    server = McpServer(service)
    for line in input_stream:
        line = line.strip()
        if not line:
            continue
        response = server.handle_raw(line)
        if response is not None:
            output_stream.write(response + "\n")
            output_stream.flush()
    return 0


def _text_result(payload: Any, *, is_error: bool = False) -> Dict[str, Any]:
    text = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False, indent=2)
    return {"content": [{"type": "text", "text": text}], "isError": bool(is_error)}


def validate_tool_arguments(arguments: Dict[str, Any]) -> None:
    """Raise :class:`InvalidRequest` when tool arguments are unusable."""
    parse_chat_request({"messages": arguments.get("messages", [])})
