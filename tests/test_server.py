"""End-to-end HTTP behaviour of one served instance."""

from __future__ import annotations

import json
import unittest

from tests import support  # noqa: F401
from tests.support import RunningServer, http, raw_http

from gardaneh.config import Config, AuthConfig, LoggingConfig, ProviderConfig, ServerConfig
from gardaneh.config import save_config
from gardaneh.instances import resolve_instance


class ServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = support.temp_root()
        cls.instance, cls.token = support.make_instance(cls.root, "served")
        cls.other_root = support.temp_root()
        _, cls.other_token = support.make_instance(cls.other_root, "intruder")
        cls.server = RunningServer(cls.instance)
        cls.port = cls.server.port

    @classmethod
    def tearDownClass(cls):
        cls.server.stop()
        support.cleanup(cls.root)
        support.cleanup(cls.other_root)

    # -- public routes -------------------------------------------------
    def test_root_and_health(self):
        status, body = http(self.port, "GET", "/")
        self.assertEqual(status, 200)
        self.assertEqual(body["name"], "gardaneh")

        status, body = http(self.port, "GET", "/healthz")
        self.assertEqual(status, 200)
        self.assertEqual(body["status"], "ok")
        self.assertEqual(body["active_service"], "mock")

        status, _ = http(self.port, "GET", "/readyz")
        self.assertEqual(status, 200)

    # -- authentication -------------------------------------------------
    def test_token_is_required(self):
        for path in ("/v1/models", "/v1/info", "/status"):
            with self.subTest(path=path):
                status, body = http(self.port, "GET", path)
                self.assertEqual(status, 401)
                self.assertEqual(body["error"]["type"], "unauthorized")

    def test_another_instance_token_is_refused(self):
        status, _ = http(self.port, "GET", "/v1/models", token=self.other_token)
        self.assertEqual(status, 401)

    def test_wrong_token_is_refused(self):
        status, _ = http(self.port, "GET", "/v1/models", token=self.token + "x")
        self.assertEqual(status, 401)

    def test_unauthorized_response_advertises_the_scheme(self):
        import urllib.error
        import urllib.request

        request = urllib.request.Request(
            "http://127.0.0.1:{}/v1/models".format(self.port))
        with self.assertRaises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(request, timeout=5)
        self.assertIn("Bearer", caught.exception.headers.get("WWW-Authenticate", ""))

    # -- authenticated routes -------------------------------------------
    def test_models(self):
        status, body = http(self.port, "GET", "/v1/models", token=self.token)
        self.assertEqual(status, 200)
        self.assertEqual([item["id"] for item in body["data"]],
                         ["mock-small", "mock-large"])

    def test_info_and_status(self):
        status, body = http(self.port, "GET", "/v1/info", token=self.token)
        self.assertEqual(status, 200)
        self.assertEqual(body["instance"], "served")
        self.assertEqual(body["active_tokens"], 1)

        status, body = http(self.port, "GET", "/status", token=self.token)
        self.assertEqual(status, 200)
        self.assertEqual(body["active_service"], "mock")
        self.assertEqual(len(body["services"]), 1)

    def test_chat_completion(self):
        status, body = http(self.port, "POST", "/v1/chat/completions",
                            token=self.token,
                            body={"messages": [{"role": "user", "content": "hi"}]})
        self.assertEqual(status, 200)
        self.assertEqual(body["object"], "chat.completion")
        self.assertEqual(body["model"], "mock-small")
        self.assertIn("hi", body["choices"][0]["message"]["content"])

    def test_validation_failure_is_a_400(self):
        status, body = http(self.port, "POST", "/v1/chat/completions", token=self.token,
                            body={"messages": [{"role": "root", "content": "x"}]})
        self.assertEqual(status, 400)
        self.assertEqual(body["error"]["type"], "invalid_request")

    def test_unknown_route_and_method(self):
        status, body = http(self.port, "GET", "/nope", token=self.token)
        self.assertEqual(status, 404)
        self.assertEqual(body["error"]["type"], "not_found")

        status, body = http(self.port, "GET", "/mcp", token=self.token)
        self.assertEqual(status, 405)
        self.assertEqual(body["error"]["type"], "method_not_allowed")

        status, _ = http(self.port, "DELETE", "/v1/models", token=self.token)
        self.assertEqual(status, 405)

    # -- MCP over HTTP ---------------------------------------------------
    def test_mcp_request_and_notification_batch(self):
        status, body = http(self.port, "POST", "/mcp", token=self.token,
                            body={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        self.assertEqual(status, 200)
        names = [tool["name"] for tool in body["result"]["tools"]]
        self.assertIn("chat_completion", names)

        status, _ = http(self.port, "POST", "/mcp", token=self.token,
                         body=[{"jsonrpc": "2.0", "method": "notifications/initialized"}])
        self.assertEqual(status, 202)

    def test_mcp_rejects_a_non_json_body(self):
        status, body = http(self.port, "POST", "/mcp", token=self.token, body=None)
        self.assertEqual(status, 400)
        self.assertEqual(body["error"]["type"], "invalid_request")

    # -- protocol limits -------------------------------------------------
    def test_declared_oversized_body_is_refused_before_reading(self):
        request = (
            "POST /v1/chat/completions HTTP/1.0\r\n"
            "Host: 127.0.0.1\r\n"
            "Content-Type: application/json\r\n"
            "Content-Length: 5000000\r\n"
            "Authorization: Bearer {token}\r\n\r\n"
        ).format(token=self.token).encode("utf-8")
        response = raw_http(self.port, request)
        self.assertIn(b"413", response)

    def test_chunked_bodies_are_refused(self):
        request = (
            "POST /v1/chat/completions HTTP/1.0\r\n"
            "Host: 127.0.0.1\r\n"
            "Transfer-Encoding: chunked\r\n"
            "Authorization: Bearer {token}\r\n\r\n"
        ).format(token=self.token).encode("utf-8")
        response = raw_http(self.port, request)
        self.assertIn(b"400", response)

    def test_bytes_never_identify_credentials(self):
        status, body = http(self.port, "GET", "/v1/info", token=self.token)
        self.assertNotIn(self.token, json.dumps(body))
        self.assertNotIn(self.token, json.dumps(
            http(self.port, "GET", "/status", token=self.token)[1]))


class AuthDisabledTests(unittest.TestCase):
    def test_requests_are_allowed_when_auth_is_switched_off(self):
        root = support.temp_root()
        self.addCleanup(support.cleanup, root)
        instance, _ = support.make_instance(root, "open")
        config = instance.config
        save_config(instance.config_file, Config(
            instance=config.instance,
            server=ServerConfig(host=config.server.host, port=config.server.port),
            auth=AuthConfig(enabled=False, tokens_file=config.auth.tokens_file),
            provider=ProviderConfig(type=config.provider.type, options=config.provider.options),
            logging=LoggingConfig(),
        ))
        relaxed = resolve_instance(root, "open")
        with RunningServer(relaxed) as server:
            status, body = http(server.port, "GET", "/v1/models")
            self.assertEqual(status, 200)
            self.assertEqual(len(body["data"]), 2)


if __name__ == "__main__":
    unittest.main()
