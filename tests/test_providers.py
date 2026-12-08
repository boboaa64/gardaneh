"""Provider adapters: the offline mock, the OpenAI-compatible one and the registry."""

from __future__ import annotations

import unittest

from tests import support  # noqa: F401

from gardaneh.errors import ConfigError, ProviderError
from gardaneh.providers.base import ChatMessage
from gardaneh.providers.http_template import _lookup, _walk
from gardaneh.providers.mock import MockProvider
from gardaneh.providers.openai_compatible import OpenAICompatibleProvider
from gardaneh.providers.registry import create_provider, known_provider_types

CLOSED_ENDPOINT = "http://127.0.0.1:1/v1"


def message(text: str = "hello") -> list:
    return [ChatMessage(role="user", content=text)]


class RegistryTests(unittest.TestCase):
    def test_known_types(self):
        self.assertEqual(known_provider_types(),
                         ["chain", "http_template", "mock", "openai_compatible"])

    def test_unknown_type_is_rejected(self):
        with self.assertRaises(ConfigError):
            create_provider("telepathy", {}, {})

    def test_factory_passes_context(self):
        provider = create_provider("mock", {}, {}, {"state_dir": "/tmp"})
        self.assertEqual(provider.context["state_dir"], "/tmp")


class MockProviderTests(unittest.TestCase):
    def test_is_deterministic(self):
        provider = MockProvider({}, {})
        first = provider.chat("mock-small", message("same"))
        second = provider.chat("mock-small", message("same"))
        self.assertEqual(first.text, second.text)
        self.assertNotEqual(first.text, provider.chat("mock-small", message("other")).text)

    def test_custom_models_and_prefix(self):
        provider = MockProvider({"models": ["only"], "prefix": "[p]"}, {})
        self.assertEqual(provider.list_models(), ["only"])
        self.assertTrue(provider.chat("only", message()).text.startswith("[p]"))

    def test_unknown_model_is_a_value_error(self):
        with self.assertRaises(ValueError):
            MockProvider({}, {}).chat("nope", message())

    def test_fail_times_then_recovery(self):
        provider = MockProvider({"fail_times": 2}, {})
        with self.assertRaises(ProviderError):
            provider.chat("mock-small", message())
        # one scripted failure is spent, one is left: the probe must still say no
        self.assertFalse(provider.probe())
        with self.assertRaises(ProviderError):
            provider.chat("mock-small", message())
        # the scripted failures are exhausted, so the member answers again
        self.assertTrue(provider.probe())
        self.assertEqual(provider.chat("mock-small", message()).model, "mock-small")

    def test_always_fail_also_fails_the_probe(self):
        provider = MockProvider({"always_fail": True}, {})
        self.assertFalse(provider.probe())
        self.assertFalse(provider.ready())
        with self.assertRaises(ProviderError):
            provider.chat("mock-small", message())

    def test_error_kind_is_reported(self):
        provider = MockProvider({"always_fail": True, "error_kind": "rate_limited"}, {})
        with self.assertRaises(ProviderError) as caught:
            provider.chat("mock-small", message())
        self.assertEqual(caught.exception.detail["kind"], "rate_limited")

    def test_tool_call_answer(self):
        provider = MockProvider(
            {"tool_call": {"name": "mock_lookup", "arguments": {"q": "x"}}}, {}
        )
        result = provider.chat("mock-small", message())
        self.assertEqual(len(result.tool_calls), 1)
        call = result.tool_calls[0]
        self.assertEqual(call["type"], "function")
        self.assertEqual(call["function"]["name"], "mock_lookup")
        self.assertIn('"q": "x"', call["function"]["arguments"])

    def test_invalid_options(self):
        for options in ({"fail_times": -1}, {"fail_times": "2"}, {"latency_ms": 99999},
                        {"error_kind": "explode"}, {"tool_call": "nope"}):
            with self.subTest(options=options), self.assertRaises(ProviderError):
                MockProvider(options, {})

    def test_no_network_required(self):
        result = MockProvider({}, {}).chat("mock-large", message())
        self.assertTrue(result.raw["simulated"])


class OpenAICompatibleTests(unittest.TestCase):
    def test_base_url_is_required_and_absolute(self):
        for options in ({}, {"base_url": "not-a-url"}, {"base_url": "ftp://x/y"}):
            with self.subTest(options=options), self.assertRaises(ProviderError):
                OpenAICompatibleProvider(options, {})

    def test_configured_models_short_circuit_discovery(self):
        provider = OpenAICompatibleProvider(
            {"base_url": CLOSED_ENDPOINT, "models": ["m1", "m2"]}, {}
        )
        self.assertEqual(provider.list_models(), ["m1", "m2"])

    def test_discovery_without_models_fails_closed(self):
        provider = OpenAICompatibleProvider({"base_url": CLOSED_ENDPOINT}, {})
        self.assertEqual(provider.list_models(), [])

    def test_chat_reports_transport_failure(self):
        provider = OpenAICompatibleProvider({"base_url": CLOSED_ENDPOINT, "models": ["m"]}, {})
        with self.assertRaises(ProviderError):
            provider.chat("m", message())

    def test_probe_reports_the_closed_endpoint_as_unhealthy(self):
        provider = OpenAICompatibleProvider({"base_url": CLOSED_ENDPOINT}, {})
        self.assertFalse(provider.probe())

    def test_credential_comes_from_the_session_first(self):
        provider = OpenAICompatibleProvider({"base_url": CLOSED_ENDPOINT}, {"api_key": "sekret"})
        self.assertEqual(provider._api_key(), "sekret")
        self.assertNotIn("sekret", str(provider.describe()))


class HttpTemplateHelpersTests(unittest.TestCase):
    def test_dotted_lookup(self):
        context = {"session": {"token": "t"}, "list": [{"a": 1}]}
        self.assertEqual(_lookup(context, "session.token"), "t")
        self.assertEqual(_lookup(context, "list.0.a"), 1)
        self.assertIsNone(_lookup(context, "session.missing"))
        self.assertIsNone(_lookup(context, "list.9.a"))
        self.assertIsNone(_lookup(context, "session.token.deeper"))

    def test_response_walk(self):
        payload = {"choices": [{"message": {"content": "hi"}}]}
        self.assertEqual(_walk(payload, "choices.0.message.content"), "hi")
        self.assertIsNone(_walk(payload, "choices.5.message.content"))
        self.assertIsNone(_walk(payload, "nope"))


if __name__ == "__main__":
    unittest.main()
