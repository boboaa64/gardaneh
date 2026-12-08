"""MCP JSON-RPC handling."""

from __future__ import annotations

import json
import unittest

from tests import support  # noqa: F401

from gardaneh.mcp import McpServer, tool_definitions
from gardaneh.service import GatewayService


class McpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = support.temp_root()
        instance, cls.token = support.make_instance(cls.root, "mcp")
        cls.service = GatewayService(instance, support.quiet_logger())
        cls.server = McpServer(cls.service)

    @classmethod
    def tearDownClass(cls):
        cls.service.close()
        support.cleanup(cls.root)

    def call(self, method, params=None, request_id=1):
        message = {"jsonrpc": "2.0", "id": request_id, "method": method}
        if params is not None:
            message["params"] = params
        return self.server.handle_message(message)

    def test_initialize(self):
        result = self.call("initialize", {})["result"]
        self.assertEqual(result["serverInfo"]["name"], "gardaneh")
        self.assertIn("protocolVersion", result)

    def test_ping(self):
        self.assertEqual(self.call("ping")["result"], {})

    def test_tools_list(self):
        tools = self.call("tools/list")["result"]["tools"]
        names = [tool["name"] for tool in tools]
        self.assertIn("chat_completion", names)
        self.assertIn("list_models", names)
        self.assertIn("gardaneh_info", names)
        for tool in tools:
            self.assertEqual(tool["inputSchema"]["type"], "object")

    def test_tools_call_list_models(self):
        response = self.call("tools/call", {"name": "list_models", "arguments": {}})
        payload = json.loads(response["result"]["content"][0]["text"])
        self.assertEqual(payload["models"], ["mock-small", "mock-large"])

    def test_tools_call_chat_completion(self):
        response = self.call("tools/call", {
            "name": "chat_completion",
            "arguments": {"messages": [{"role": "user", "content": "via mcp"}]},
        })
        payload = json.loads(response["result"]["content"][0]["text"])
        self.assertIn("via mcp", payload["choices"][0]["message"]["content"])
        self.assertFalse(response["result"]["isError"])

    def test_tool_error_is_reported_inside_the_result(self):
        response = self.call("tools/call", {
            "name": "chat_completion",
            "arguments": {"messages": [{"role": "user", "content": "x"}],
                          "temperature": 99},
        })
        self.assertTrue(response["result"]["isError"])
        self.assertEqual(json.loads(response["result"]["content"][0]["text"])["error"],
                         "invalid_request")

    def test_unknown_tool_and_method(self):
        self.assertEqual(
            self.call("tools/call", {"name": "nope", "arguments": {}})["error"]["code"], -32601)
        self.assertEqual(self.call("does/not/exist")["error"]["code"], -32601)

    def test_bad_params(self):
        message = {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": []}
        self.assertEqual(self.server.handle_message(message)["error"]["code"], -32602)

    def test_notifications_get_no_reply(self):
        self.assertIsNone(self.server.handle_message(
            {"jsonrpc": "2.0", "method": "notifications/initialized"}))
        self.assertIsNone(self.server.handle_raw(json.dumps([
            {"jsonrpc": "2.0", "method": "notifications/initialized"}
        ])))

    def test_batch_mix(self):
        raw = json.dumps([
            {"jsonrpc": "2.0", "id": 1, "method": "ping"},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
        ])
        responses = json.loads(self.server.handle_raw(raw))
        self.assertEqual(len(responses), 1)
        self.assertEqual(responses[0]["id"], 1)

    def test_parse_and_protocol_errors(self):
        self.assertEqual(json.loads(self.server.handle_raw("{oops"))["error"]["code"], -32700)
        self.assertEqual(self.server.handle_message("nope")["error"]["code"], -32600)
        self.assertEqual(self.server.handle_message({"id": 1})["error"]["code"], -32600)
        self.assertEqual(
            self.server.handle_message({"jsonrpc": "3.0", "id": 1, "method": "ping"})["error"]["code"],
            -32600)
        self.assertEqual(self.server.handle_raw("[]") and
                         json.loads(self.server.handle_raw("[]"))["error"]["code"], -32600)

    def test_tool_definitions_are_stable(self):
        first = tool_definitions()
        second = tool_definitions()
        self.assertEqual(first, second)
        self.assertIsNot(first, second)


if __name__ == "__main__":
    unittest.main()
