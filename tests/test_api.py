"""OpenAI-compatible request parsing and response construction."""

from __future__ import annotations

import unittest

from tests import support  # noqa: F401

from gardaneh.api import (
    MAX_MESSAGES,
    completion_payload,
    models_payload,
    new_request_id,
    parse_chat_request,
)
from gardaneh.errors import InvalidRequest
from gardaneh.providers.base import ChatMessage


class ParseChatRequestTests(unittest.TestCase):
    def test_minimal_request(self):
        model, messages, temperature, max_tokens = parse_chat_request(
            {"messages": [{"role": "user", "content": "hi"}]}
        )
        self.assertEqual(model, "")
        self.assertEqual(messages, [ChatMessage(role="user", content="hi")])
        self.assertEqual(temperature, 0.2)
        self.assertIsNone(max_tokens)

    def test_full_request(self):
        model, messages, temperature, max_tokens = parse_chat_request({
            "model": "mock-small",
            "temperature": 1.5,
            "max_tokens": 64,
            "messages": [
                {"role": "system", "content": "be brief"},
                {"role": "user", "content": [{"type": "text", "text": "hi"}]},
            ],
        })
        self.assertEqual(model, "mock-small")
        self.assertEqual(len(messages), 2)
        self.assertEqual(messages[1].content, "hi")
        self.assertEqual(temperature, 1.5)
        self.assertEqual(max_tokens, 64)

    def test_rejections(self):
        cases = {
            "not an object": "nope",
            "no messages": {},
            "empty messages": {"messages": []},
            "bad role": {"messages": [{"role": "root", "content": "x"}]},
            "missing content": {"messages": [{"role": "user"}]},
            "bad content type": {"messages": [{"role": "user", "content": 42}]},
            "model type": {"model": 1, "messages": [{"role": "user", "content": "x"}]},
            "temperature range": {"temperature": 9, "messages": [{"role": "user", "content": "x"}]},
            "temperature type": {"temperature": "warm",
                                 "messages": [{"role": "user", "content": "x"}]},
            "max_tokens range": {"max_tokens": 0,
                                 "messages": [{"role": "user", "content": "x"}]},
            "max_tokens type": {"max_tokens": "many",
                                "messages": [{"role": "user", "content": "x"}]},
        }
        for label, payload in cases.items():
            with self.subTest(case=label), self.assertRaises(InvalidRequest):
                parse_chat_request(payload)

    def test_message_count_limit(self):
        payload = {"messages": [{"role": "user", "content": "x"}] * (MAX_MESSAGES + 1)}
        with self.assertRaises(InvalidRequest):
            parse_chat_request(payload)


class ResponseShapeTests(unittest.TestCase):
    def test_models_payload(self):
        payload = models_payload(["a", "b"], provider_type="mock")
        self.assertEqual([item["id"] for item in payload["data"]], ["a", "b"])
        self.assertEqual(payload["data"][0]["object"], "model")

    def test_completion_payload_plain(self):
        payload = completion_payload(model="m", text="hi", request_id="r1",
                                     provider_type="mock", usage={"a": 1}, created=5)
        choice = payload["choices"][0]
        self.assertEqual(payload["created"], 5)
        self.assertEqual(choice["finish_reason"], "stop")
        self.assertNotIn("tool_calls", choice["message"])
        self.assertNotIn("x_gardaneh_service", payload)

    def test_completion_payload_with_tool_call_and_route(self):
        payload = completion_payload(
            model="m", text="call", request_id="r2", provider_type="chain",
            routed_via="standby",
            tool_calls=[{"id": "c1", "type": "function",
                         "function": {"name": "t", "arguments": "{}"}}],
        )
        choice = payload["choices"][0]
        self.assertEqual(choice["finish_reason"], "tool_calls")
        self.assertEqual(choice["message"]["tool_calls"][0]["id"], "c1")
        self.assertEqual(payload["x_gardaneh_service"], "standby")

    def test_request_ids_are_unique(self):
        self.assertNotEqual(new_request_id(), new_request_id())


if __name__ == "__main__":
    unittest.main()
